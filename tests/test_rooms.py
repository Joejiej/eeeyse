"""研讨室：只读分析工具、材料冻结、讨论、A/B 档试验审批、报告与审校、采纳规则、沙箱隔离、接口。模型调用全部用桩。"""
import json
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from eeeyse.core import config
from eeeyse.data.sources.github import ingest
from eeeyse.features.profile import service as profile
from eeeyse.features.rooms import tools as room_tools
from eeeyse.features.rooms import service as rooms
from eeeyse.features.rooms import sandbox
from eeeyse import server
from eeeyse.llm import runner
from conftest import open_db
from test_report import root, snaps  # noqa: F401
from test_settings import mem_keyring  # noqa: F401

H = {"X-Eeeyse-Token": server.TOKEN}


@pytest.fixture
def con(root, mem_keyring):  # noqa: F811
    cfg, c = open_db(root)
    ingest.ingest_all(c, cfg)
    return c


REPORT = {"title": "a/fast 值不值得用", "question": "a/fast 和 b/slow 选哪个", "summary": "选 a/fast。", "background": "b", "method": "m",
          "experiments": [{"id": 1, "title": "对比", "finding": "a/fast 增长更快"}],
          "findings": [{"claim": "a/fast 增长更快", "evidence": ["[E1] 较上期 +70"], "confidence": "高"},
                       {"claim": "b/slow 更成熟", "evidence": ["领域知识"], "confidence": "低"}],
          "conclusion": "选 a/fast", "limitations": ["只有三天数据"], "next_steps": ["再看一周"]}


class FakeRun:
    """替代 runner.run：按系统提示词里的任务标签返回桩结果；记录调用。"""

    def __init__(self, plan=None, review=True):
        self.calls, self.plan, self.review = [], plan, review

    def __call__(self, con, role, prompt, *, system="", schema=None, **kw):
        self.calls.append(SimpleNamespace(role=role, prompt=prompt, system=system, kw=kw))
        if "<report_review_task>" in system:
            data = {"verdicts": [{"index": 0, "ok": True, "issues": []}, {"index": 1, "ok": False, "issues": ["没有依据"]}], "overall": "第二条依据不足"}
            return SimpleNamespace(ok=self.review, data=data if self.review else None, model="fake", latency_ms=1, errors=[] if self.review else ["x"])
        if "<report_task>" in system:
            return SimpleNamespace(ok=True, data=REPORT, model="fake", latency_ms=1, errors=[])
        assert "<room_task>" in system
        data = {"blocks": [{"type": "text", "text": "先对比两者的增长。"}, {"type": "actions", "items": ["设计一个试验"]}],
                "suggest_report": "Interpret" in prompt}
        if self.plan:
            data["experiment"], self.plan = self.plan, None
        return SimpleNamespace(ok=True, data=data, model="fake", latency_ms=1, errors=[])


PLAN_A = {"title": "对比增长", "hypothesis": "a/fast 增长更快", "tier": "A", "tool": "compare", "params": {"keys": ["a/fast", "b/slow", "ghost/x"]},
          "data": ["快照"], "steps": ["对比星数"], "est_seconds": 3}


# ---------------------------------------------------------------- 工具

def test_tools_read_frozen_snapshot(con):
    ds = room_tools.dataset(con, "github-ai", None)
    assert ds["kind"] == "github" and ds["day"] == "2026-11-25" and ds["prev"] == "2026-11-24"
    assert "c/noise" not in ds["rows"]                                                   # 人工排除规则已应用
    assert ds["rows"]["a/fast"]["delta"] == 70
    old = room_tools.dataset(con, "github-ai", "2026-11-24")                              # 冻结在开室日
    assert old["day"] == "2026-11-24" and old["rows"]["a/fast"]["metric"] == 190
    r = room_tools.run(con, "github-ai", "2026-11-25", "compare", {"keys": ["a/fast", "B/SLOW", "ghost/x"]})
    assert r["missing"] == ["ghost/x"] and r["blocks"][0]["type"] == "table" and len(r["blocks"][0]["rows"]) == 2
    s = room_tools.run(con, "github-ai", "2026-11-25", "series", {"keys": ["a/fast"]})
    assert "11-22 100 → 11-24 190 → 11-25 260" in s["summary"]
    f = room_tools.run(con, "github-ai", "2026-11-25", "filter", {"min_delta": 50})
    assert "共 2 个" in f["summary"]
    assert room_tools.run(con, "github-ai", "2026-11-25", "category_stats", {})["blocks"]
    with pytest.raises(room_tools.ToolError):
        room_tools.run(con, "github-ai", None, "shell", {})
    with pytest.raises(room_tools.ToolError):
        room_tools.run(con, "github-ai", None, "compare", {"keys": ["ghost/x"]})


# ---------------------------------------------------------------- 研讨室与材料

def test_room_materials_and_isolation(con):
    r = rooms.create(con, "github-ai", "选框架", "a/fast 和 b/slow 选哪个", "给出推荐", pin="a/fast")
    assert r["snapshot_day"] == "2026-11-25" and r["expert"]["id"] == "ai-agent"
    m = r["materials"][0]
    assert m["kind"] == "item" and m["item"]["card"]["tagline"] == "很快的框架" and m["item"]["data"]["metric"] == 260
    rid = r["id"]
    assert len(rooms.pin_item(con, rid, "a/fast")["materials"]) == 1                      # 重复钉入不重复
    with pytest.raises(rooms.RoomError, match="快照里没有"):
        rooms.pin_item(con, rid, "ghost/x")
    with pytest.raises(rooms.RoomError, match="只支持文本文件"):
        rooms.add_text(con, rid, "upload", "a.exe", "x")
    with pytest.raises(rooms.RoomError, match="超过 1 MB"):
        rooms.add_text(con, rid, "upload", "a.txt", "x" * 1_000_001)
    r = rooms.add_text(con, rid, "note", "", "我更在意维护活跃度")
    assert [x["kind"] for x in r["materials"]] == ["item", "note"]
    assert [x["title"] for x in rooms.search(con, rid, "fast")] == ["a/fast"]
    assert rooms.list_rooms(con, "github-ai")[0]["materials"] == 2
    # 研讨室消息不进入任务群聊
    rooms.post_user(con, rid, "你好")
    assert con.execute("SELECT count(*) FROM room_message").fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM chat_message").fetchone()[0] == 0
    rooms.archive(con, rid, True)
    with pytest.raises(rooms.RoomError, match="已归档"):
        rooms.post_user(con, rid, "还在吗")


# ---------------------------------------------------------------- 讨论与 A 档试验

def test_reply_and_tier_a_experiment(con):
    rid = rooms.create(con, "github-ai", "选框架", "a/fast 和 b/slow 选哪个", pin="a/fast")["id"]
    rooms.add_text(con, rid, "note", "偏好", "我更在意维护活跃度")
    rooms.post_user(con, rid, "怎么选？")
    fake = FakeRun(plan=PLAN_A)
    out = rooms.expert_reply(con, rid, run=fake)
    c = fake.calls[0]
    assert c.role == "expert" and "<evidence>" in c.system
    assert "Snapshot day: 2026-11-25" in c.prompt and "[M1] item · a/fast" in c.prompt and "速读卡：很快的框架" in c.prompt
    assert "[M2] note" in c.prompt and "User: 怎么选？" in c.prompt and "inputs/items.csv" in c.prompt
    e = out["experiment"]
    assert e["status"] == "proposed" and e["tier"] == "A" and e["message_id"] == out["message"]["id"]
    with pytest.raises(rooms.RoomError, match="没有这个试验"):
        rooms.decide(con, rid, 999, True)
    res = rooms.decide(con, rid, e["id"], True, run=fake)
    assert res["experiment"]["status"] == "done" and res["experiment"]["result"]["missing"] == ["ghost/x"]
    assert res["reply"]["message"]["meta"]["suggest_report"] is True                        # 解读
    assert fake.calls[-1].kw["purpose"] == "room_interpret" and "[E1] tier A · 对比增长 · done" in fake.calls[-1].prompt
    msgs = rooms.get(con, rid)["messages"]
    assert [m["sender"] for m in msgs] == ["user", "expert", "system", "expert"]
    assert msgs[2]["blocks"][0]["type"] == "callout" and msgs[2]["blocks"][1]["type"] == "table"
    with pytest.raises(rooms.RoomError, match="已经处理过"):
        rooms.decide(con, rid, e["id"], True, run=fake)


def test_reject_with_feedback_revises(con):
    rid = rooms.create(con, "github-ai", "选框架")["id"]
    rooms.post_user(con, rid, "怎么选？")
    fake = FakeRun(plan=PLAN_A)
    eid = rooms.expert_reply(con, rid, run=fake)["experiment"]["id"]
    fake.plan = dict(PLAN_A, title="改过的方案")
    out = rooms.decide(con, rid, eid, False, "加上 d/new", run=fake)
    assert out["experiment"]["status"] == "rejected" and out["reply"]["experiment"]["title"] == "改过的方案"
    assert "修改意见：加上 d/new" in fake.calls[-1].prompt
    eid2 = out["reply"]["experiment"]["id"]
    assert rooms.decide(con, rid, eid2, False)["reply"] is None                              # 只拒绝，不追问


def test_invalid_plans_are_dropped():
    assert rooms._sanitize_plan(dict(PLAN_A, tool="rm")) is None
    assert rooms._sanitize_plan({"tier": "C"}) is None
    assert rooms._sanitize_plan(dict(PLAN_A, tier="B", code="")) is None
    assert rooms._sanitize_plan(dict(PLAN_A, est_seconds=9999))["est_seconds"] == 120


# ---------------------------------------------------------------- B 档沙箱

needs_sandbox = pytest.mark.skipif(not sandbox.available(), reason="B 档沙箱只在 macOS 上可用")

PROBE = r'''
import json, os, socket, urllib.request
out = {}
def t(name, fn):
    try:
        fn(); out[name] = "ok"
    except Exception as e:
        out[name] = "denied:" + type(e).__name__
t("read_inputs", lambda: open("../../inputs/items.csv").read())
t("write_run", lambda: open("x.txt", "w").write("hi"))
t("write_tmp", lambda: open("/tmp/eeeyse_probe.txt", "w").write("x"))
t("write_room", lambda: open("../../inputs/evil.txt", "w").write("x"))
t("read_home", lambda: open(os.path.expanduser("~real/.zshrc")).read())
t("read_secret", lambda: open(SECRET).read())
t("net", lambda: socket.create_connection(("127.0.0.1", PORT), timeout=2))
t("dns", lambda: socket.getaddrinfo("example.com", 80))
json.dump({"blocks": [{"type": "kv", "items": [{"label": k, "value": v} for k, v in out.items()]}]}, open("result.json", "w"))
print(json.dumps(out))
'''


@needs_sandbox
def test_sandbox_denies_network_and_outside_files(con, tmp_path):
    rid = rooms.create(con, "github-ai", "沙箱", pin="a/fast")["id"]
    secret = Path.home() / ".eeeyse_sandbox_probe"
    secret.write_text("secret", encoding="utf-8")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    try:
        code = PROBE.replace("~real", str(Path.home())).replace("SECRET", repr(str(secret))).replace("PORT", str(srv.getsockname()[1]))
        res = sandbox.run(con, rid, 1, code)
    finally:
        srv.close()
        secret.unlink()
    assert res["error"] is None, res["stderr"]
    got = json.loads(res["summary"].splitlines()[-1])
    assert got["read_inputs"] == "ok" and got["write_run"] == "ok"
    for k in ("write_tmp", "write_room", "read_secret", "net", "dns"):
        assert got[k].startswith("denied"), (k, got)
    assert not Path("/tmp/eeeyse_probe.txt").exists()
    assert {f["name"] for f in res["files"]} >= {"x.txt", "result.json"}
    assert res["blocks"][0]["type"] == "kv"
    assert sandbox.output_file(rid, 1, "x.txt").read_text(encoding="utf-8") == "hi"
    with pytest.raises(sandbox.SandboxError):
        sandbox.output_file(rid, 1, "../../inputs/items.csv")


@needs_sandbox
def test_tier_b_flow_and_failures(con):
    rid = rooms.create(con, "github-ai", "沙箱")["id"]
    rooms.post_user(con, rid, "算一下")
    code = "import csv\nrows = list(csv.DictReader(open('../../inputs/items.csv')))\nprint('共', len(rows), '个')\n"
    fake = FakeRun(plan=dict(PLAN_A, tier="B", tool=None, params=None, code=code, title="数条目"))
    eid = rooms.expert_reply(con, rid, run=fake)["experiment"]["id"]
    res = rooms.decide(con, rid, eid, True, run=fake)
    assert res["experiment"]["status"] == "done" and "共 3 个" in res["experiment"]["result"]["summary"]
    bad = sandbox.run(con, rid, 2, "import requests\n")
    assert "退出码" in bad["error"] and "ModuleNotFoundError" in bad["error"]
    with pytest.raises(sandbox.SandboxError):
        sandbox.room_dir("../etc")


# ---------------------------------------------------------------- 报告与采纳

def test_report_review_and_markdown(con):
    rid = rooms.create(con, "github-ai", "选框架", "a/fast 和 b/slow 选哪个", pin="a/fast")["id"]
    with pytest.raises(rooms.RoomError, match="还没有讨论"):
        rooms.write_report(con, rid, run=FakeRun())
    rooms.post_user(con, rid, "怎么选？")
    rooms.expert_reply(con, rid, run=FakeRun())
    fake = FakeRun()
    rep = rooms.write_report(con, rid, run=fake)
    assert [c.role for c in fake.calls] == ["expert", "reviewer"]
    assert "<report>" in fake.calls[1].prompt and "a/fast 增长更快" in fake.calls[1].prompt
    assert rep["version"] == 1 and rep["status"] == "reviewed" and rep["review"]["verdicts"][1]["ok"] is False
    rep2 = rooms.write_report(con, rid, run=FakeRun(review=False))
    assert rep2["version"] == 2 and rep2["status"] == "draft"
    assert rooms.finalize(con, rid, rep["id"])["status"] == "final"
    md = rooms.report_markdown(con, rid, rep["id"])
    assert md.startswith("# a/fast 值不值得用") and "定稿" in md and "⚠ 审校：没有依据" in md and "- E1 对比" in md


def test_adopt_rules(con):
    rid = rooms.create(con, "github-ai", "选框架", pin="a/fast")["id"]
    r = rooms.adopt(con, rid, "memory", "a/fast 增长快", source={"message_id": 3})
    a = r["adoptions"][0]
    assert a["status"] == "candidate" and a["payload"]["source"]["room"] == rid and a["payload"]["source"]["message_id"] == 3
    r = rooms.adopt(con, rid, "watchlist", ref="a/fast")
    assert r["adoptions"][0]["status"] == "applied"
    assert profile.get_layer(con, "task", "github-ai")["watchlist"] == ["a/fast"]
    with pytest.raises(rooms.RoomError, match="只能把钉入"):
        rooms.adopt(con, rid, "watchlist", ref="b/slow")
    with pytest.raises(rooms.RoomError, match="规则还没定"):
        rooms.adopt(con, rid, "publish")
    with pytest.raises(rooms.RoomError, match="内容是空的"):
        rooms.adopt(con, rid, "memory", "")


# ---------------------------------------------------------------- 接口

def test_endpoints(root, monkeypatch, mem_keyring):  # noqa: F811
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setenv("EEEYSE_DB", str(root / "data" / "t.db"))
    config.load.cache_clear()
    cfg, c = open_db(root)
    ingest.ingest_all(c, cfg)
    fake = FakeRun(plan=PLAN_A)
    monkeypatch.setattr(runner, "run", fake)
    client = TestClient(server.app, base_url="http://127.0.0.1:8770")
    assert client.post("/api/w/github-ai/rooms", json={"title": "x"}).status_code == 403
    assert client.post("/api/w/nope/rooms", json={"title": "x"}, headers=H).status_code == 404
    r = client.post("/api/w/github-ai/rooms", json={"title": "选框架", "question": "选哪个", "pin": "a/fast"}, headers=H).json()
    rid = r["id"]
    assert client.get("/api/w/github-ai/rooms").json()["rooms"][0]["id"] == rid
    page = client.get(f"/w/github-ai/r/{rid}").text
    assert "/static/room.js" in page and server.TOKEN in page and "/static/chat.js" not in page
    assert client.get(f"/api/rooms/{rid}/search", params={"q": "slow"}).json()["items"][0]["key"] == "b/slow"
    assert client.post(f"/api/rooms/{rid}/materials", json={"kind": "item", "ref": "b/slow"}, headers=H).json()["materials"][1]["ref"] == "b/slow"
    assert client.post(f"/api/rooms/{rid}/materials", json={"kind": "upload", "title": "a.sh", "content": "x"}, headers=H).status_code == 400
    mid = client.get(f"/api/rooms/{rid}").json()["materials"][1]["id"]
    assert [m["ref"] for m in client.delete(f"/api/rooms/{rid}/materials/{mid}", headers=H).json()["materials"]] == ["a/fast"]
    assert client.delete("/api/rooms/r-000000/materials/1", headers=H).status_code == 404
    assert client.post(f"/api/rooms/{rid}/messages", json={"text": "怎么选"}).status_code == 403
    assert client.post(f"/api/rooms/{rid}/messages", json={"text": "怎么选"}, headers=H).json()["message"]["sender"] == "user"
    out = client.post(f"/api/rooms/{rid}/reply", headers=H).json()
    eid = out["experiment"]["id"]
    d = client.post(f"/api/rooms/{rid}/experiments/{eid}/decide", json={"approve": True}, headers=H).json()
    assert d["experiment"]["status"] == "done" and d["reply"]
    rep = client.post(f"/api/rooms/{rid}/reports", headers=H).json()
    assert client.post(f"/api/rooms/{rid}/reports/{rep['id']}/finalize", headers=H).json()["status"] == "final"
    md = client.get(f"/api/rooms/{rid}/reports/{rep['id']}.md")
    assert md.status_code == 200 and "attachment" in md.headers["content-disposition"]
    assert client.post(f"/api/rooms/{rid}/adopt", json={"kind": "publish"}, headers=H).status_code == 400
    assert client.post(f"/api/rooms/{rid}/adopt", json={"kind": "memory", "text": "结论"}, headers=H).json()["adoptions"][0]["kind"] == "memory"
    assert client.get(f"/api/rooms/{rid}/experiments/{eid}/files/..%2F..%2Fx").status_code == 404
    assert client.get("/api/rooms/r-000000").status_code == 404
    html = client.get("/w/github-ai").text
    assert 'data-tab="rooms"' in html and "EeeyseRooms" in html
    config.load.cache_clear()


# ---------------------------------------------------------------- 自动构建的任务（通用数据层）

def test_generic_task_tools(tmp_root, monkeypatch, mem_keyring):  # noqa: F811
    import test_autopilot as ta
    from eeeyse.data.intake import items as datareq
    _, c = open_db(ta.make_root(tmp_root))
    ta.settings.add_custom(c, None, "gw", "https://api.example.com/v1")
    ta.settings.set_key(c, "custom-gw", ta.SECRET)
    for role in ("concierge", "architect", "analyst", "editor", "reviewer", "expert"):
        ta.settings.update_role(c, role, provider_id="custom-gw", model="gpt-main")
    wid, req, _ = ta._ready(c, monkeypatch)
    r1 = datareq.receive(c, req, ta.batch(req["id"], "b-one", n=4, day="2026-11-24"), "push")
    assert r1["status"] == "accepted", r1
    assert datareq.receive(c, req, ta.batch(req["id"], "b-two", n=4, day="2026-11-25", cites=15), "push")["status"] == "accepted"
    ds = room_tools.dataset(c, wid, None)
    assert ds["kind"] == "generic" and ds["day"] == "2026-11-25" and ds["metric_label"] == "引用" and len(ds["rows"]) == 4
    k = "https://example.org/p/1"
    assert ds["rows"][k]["metric"] == 16 and ds["rows"][k]["delta"] == 5
    r = room_tools.run(c, wid, None, "compare", {"keys": ["论文 1", "论文 2"]})
    assert len(r["blocks"][0]["rows"]) == 2 and "引用 16" in r["summary"]
    assert "11-24 11 → 11-25 16" in room_tools.run(c, wid, None, "series", {"keys": [k]})["summary"]
    room = rooms.create(c, wid, "看论文", pin="论文 1")
    assert room["materials"][0]["ref"] == k and room["materials"][0]["item"]["data"]["delta"] == 5


def test_sandbox_module_imports_without_resource():
    """Windows 上没有 resource 模块：沙箱模块照常导入，B 档试验关闭。"""
    import subprocess
    import sys
    code = ("import sys; sys.modules['resource'] = None\n"
            "from eeeyse.features.rooms import sandbox\n"
            "assert sandbox.resource is None and not sandbox.available()\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
