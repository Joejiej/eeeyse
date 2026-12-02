"""工作任务自动构建：模块定义、需求单、数据交付与校验、编排器、流水线与自动检查。模型调用全部用桩。"""
import json
import os
import re
import stat
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from eeeyse.features.autopilot import service as autopilot
from eeeyse.core import config
from eeeyse.data.intake import items as datareq
from eeeyse.features.autopilot import modules
from eeeyse.features.autopilot import pipeline
from eeeyse import server
from eeeyse.llm import settings
from eeeyse.features.workspace import service as workspace
from eeeyse.llm import client as llm
from conftest import make_root, open_db
from test_settings import SECRET, mem_keyring  # noqa: F401
from test_workspace import ANSWERS, charter

SPEC = {
    "kind": "stream", "name": "RAG 论文与方案", "rationale": "论文按时间到达，适合信息流。",
    "entity": {"name": "论文", "key": "url", "title": "title", "url": "url", "summary": "abstract", "time": "published"},
    "fields": [{"name": "url", "type": "url", "required": True, "desc": "链接"},
               {"name": "title", "type": "string", "required": True, "desc": "标题"},
               {"name": "abstract", "type": "text", "required": False, "desc": "摘要"},
               {"name": "published", "type": "datetime", "required": True, "desc": "发布时间"},
               {"name": "citations", "type": "int", "required": False, "desc": "引用数"}],
    "metrics": [{"name": "citations", "label": "引用", "unit": "次"}],
    "categories": [{"id": "retrieval", "label": "检索", "desc": "召回与索引"}, {"id": "eval", "label": "评估", "desc": "RAG 评估"}],
    "attachments": [{"name": "body", "label": "正文摘录", "max_kb": 1}],
    "checks": {"min_items": 3, "max_drop_pct": 50},
    "cards": {"fields": ["tagline", "what", "highlights"]},
    "cadence": {"freq": "daily", "at": "09:30"},
}


def reply(obj):
    return {"choices": [{"message": {"content": json.dumps(obj, ensure_ascii=False)}}], "usage": {"prompt_tokens": 50, "completion_tokens": 50}}


class FakeModel:
    """按系统提示词里的任务标签返回桩结果；记录所有调用。"""

    def __init__(self, expert_mode="reuse", spec=None, bad_spec_first=False, review_ok=True):
        self.calls, self.expert_mode, self.spec = [], expert_mode, spec or SPEC
        self.bad_spec_first, self.review_ok = bad_spec_first, review_ok

    def __call__(self, url, h, body, timeout=90):
        sys_msg, user = body["messages"][0]["content"], body["messages"][1]["content"]
        self.calls.append((sys_msg, user))
        if "<charter_task>" in sys_msg:
            return reply(charter(self.expert_mode, "ai-agent" if self.expert_mode == "reuse" else ""))
        if "<module_design_task>" in sys_msg:
            if self.bad_spec_first and "<validation_errors>" not in user:
                return reply(dict(self.spec, entity=dict(self.spec["entity"], key="nope")))
            return reply(self.spec)
        if "<hiring_task>" in sys_msg and "Draft the job description" in user:
            return reply({"title": "RAG 工程专家", "domain": "检索增强生成", "responsibilities": ["评估", "点评", "答疑"],
                          "typical_questions": ["哪个方案好", "怎么评估"], "out_of_scope": ["模型训练"], "style": "直接"})
        if "<hiring_task>" in sys_msg and "Reply as the candidate" in user:
            return reply({"understanding": "明白", "boundary_questions": ["含闭源吗"], "additions": ["关注成本"], "first_focus": ["评估集"]})
        if "<hiring_task>" in sys_msg and "Finalise the hire" in user:
            return reply({"job": {"title": "RAG 工程专家", "domain": "检索增强生成与评估", "responsibilities": ["评估", "点评", "答疑"],
                                  "typical_questions": ["哪个方案好", "怎么评估"], "out_of_scope": ["模型训练"], "style": "直接"},
                          "decisions": ["闭源方案只做对照"], "persona": "You are the RAG engineering expert. " * 12,
                          "skills": [{"name": "检索评估", "desc": "看召回"}, {"name": "方案对比", "desc": "比较取舍"}, {"name": "成本估算", "desc": "算成本"}]})
        if "<classify_task>" in sys_msg:
            keys = re.findall(r"^- (i\d+) \|", user, re.M)
            return reply({"items": [{"key": k, "category": "retrieval" if i % 2 == 0 else "eval", "relevance": 0.9 - i * 0.05, "reason": "相关"}
                                    for i, k in enumerate(keys)]})
        if "<card_task>" in sys_msg:
            keys = re.findall(r"^### (i\d+) ·", user, re.M)
            return reply({"cards": [{"key": k, "tagline": "一句话", "what": "做什么", "highlights": ["亮点"], "sources": ["字段 abstract"]} for k in keys]})
        if "<card_review_task>" in sys_msg:
            keys = re.findall(r'"key": "([^"]+)"', user)
            return reply({"verdicts": [{"key": k, "ok": self.review_ok, "issues": [] if self.review_ok else ["数字无出处"]} for k in keys]})
        if "<daily_review_task>" in sys_msg:
            keys = re.findall(r"^- (i\d+) \|", user, re.M)[:3]
            return reply({"headline": "今天重点是检索", "projects": [
                {"project": k, "verdict": "值得关注", "prospects": "p", "flaws": "f", "fit": "x", "confidence": "中",
                 "evidence": ["速读卡：一句话"], "change": "新评"} for k in keys],
                "combos": [], "insights": [{"title": "t", "insight": "i", "explain": "e", "evidence": ["e"]}],
                "for_you": [{"suggestion": "s", "why_you": "w", "effort": "小", "evidence": ["e"]}]})
        if "<home_page_task>" in sys_msg:
            return reply({"headline": "今天的 RAG 重点", "lead": "导语", "sections": [
                {"title": "数字", "size": "half", "blocks": [{"type": "text", "text": "x"}]},
                {"title": "重点", "size": "half", "blocks": [{"type": "text", "text": "y"}]}]})
        return reply({"blocks": [{"type": "text", "text": "ok"}]})


@pytest.fixture
def con(tmp_root, mem_keyring):  # noqa: F811
    _, c = open_db(make_root(tmp_root))
    settings.add_custom(c, None, "gw", "https://api.example.com/v1")
    settings.set_key(c, "custom-gw", SECRET)
    for role in ("concierge", "architect", "analyst", "editor", "reviewer", "expert"):
        settings.update_role(c, role, provider_id="custom-gw", model="gpt-main")
    return c


def confirmed(con, monkeypatch, fake):
    monkeypatch.setattr(llm, "post_json", fake)
    wid = workspace.create(con, ANSWERS)["id"]
    workspace.draft_charter(con, wid)
    workspace.confirm(con, wid)
    return wid


def item(i, title=None, day="2026-11-25", cites=10, body="正文" * 10):
    return {"fields": {"url": f"https://example.org/p/{i}", "title": title or f"论文 {i}", "abstract": f"摘要 {i}",
                       "published": f"{day}T08:00:00Z", "citations": cites + i}, "attachments": {"body": body}}


def batch(rid, bid, n=4, day="2026-11-25", **kw):
    return {"schema": "eeeyse.batch/1", "request_id": rid, "batch_id": bid, "period": day, "produced_at": day + "T09:00:00",
            "items": [item(i, day=day, **kw) for i in range(n)]}


# ---------------------------------------------------------------- 模块定义

def test_module_validation():
    assert modules.validate(SPEC) == []
    bad = json.loads(json.dumps(SPEC))
    bad["entity"]["key"] = "nope"
    bad["kind"] = "ranked"
    bad["metrics"] = [{"name": "title", "label": "x"}]
    bad["categories"][0]["id"] = "Bad-Id"
    bad["attachments"][0]["max_kb"] = 99
    errs = " ".join(modules.validate(bad))
    for frag in ("entity.key", "int 或 float", "分类 id", "max_kb"):
        assert frag in errs
    s2 = json.loads(json.dumps(SPEC))
    s2["entity"]["time"] = ""
    assert any("stream" in e for e in modules.validate(s2))
    s3 = dict(SPEC, kind="ranked", metrics=[])
    assert any("至少要有 1 个指标" in e for e in modules.validate(s3))
    s4 = json.loads(json.dumps(SPEC))
    s4["fields"] += [{"name": f"x{i}", "type": "string", "required": True, "desc": "x"} for i in range(3)]
    s4["fields"] += [{"name": "stars_growth_7d", "type": "int", "required": False, "desc": "增长"},
                     {"name": "category", "type": "string", "required": False, "desc": "分类"}]
    errs4 = " ".join(modules.validate(s4))
    assert "最多 5 个" in errs4 and "stars_growth_7d" in errs4 and "字段 category" in errs4


def test_architect_retries_until_valid(con, monkeypatch):
    fake = FakeModel(bad_spec_first=True)
    wid = confirmed(con, monkeypatch, fake)
    m = modules.draft(con, wid)
    assert m["kind"] == "stream" and m["meta"]["attempts"] == 2 and m["id"] == f"{wid}-m1"
    arch = [u for s, u in fake.calls if "<module_design_task>" in s]
    assert len(arch) == 2 and "<validation_errors>" in arch[1] and "entity.key" in arch[1]
    assert "<charter>" in arch[0] and "<work_task>" in [s for s, u in fake.calls if "<module_design_task>" in s][0]


# ---------------------------------------------------------------- 需求单与交付

def _ready(con, monkeypatch, fake=None):
    fake = fake or FakeModel()
    wid = confirmed(con, monkeypatch, fake)
    autopilot.advance(con, wid)
    return wid, datareq.for_workspace(con, wid), fake


def test_request_issue_file_and_token(con, monkeypatch):
    wid, req, _ = _ready(con, monkeypatch)
    path = req["outbox_file"]
    if os.name != "nt":                     # Windows 没有 POSIX 权限位，文件靠用户目录的 NTFS 权限保护
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    spec = json.load(open(path, encoding="utf-8"))
    assert spec["schema"] == "eeeyse.data_request/1" and spec["token"] and spec["request_id"] == req["id"]
    assert spec["hints"]["user_sources"] == ["https://github.com/topics/rag"] and spec["entity"]["key"] == "url"
    assert spec["delivery"]["push"]["url"].endswith(f"/api/inbox/{req['id']}")
    row = con.execute("SELECT token_hash, spec FROM data_request WHERE id=?", (req["id"],)).fetchone()
    assert spec["token"] not in row["token_hash"] and spec["token"] not in row["spec"]
    assert datareq.issue(con, wid)["id"] == req["id"]                      # 幂等
    datareq.check_token(con, req["id"], spec["token"])
    with pytest.raises(PermissionError):
        datareq.check_token(con, req["id"], "wrong")


def test_batch_validation_and_ingest(con, monkeypatch):
    wid, req, _ = _ready(con, monkeypatch)
    rid = req["id"]
    bad = batch(rid, "b-bad1", n=4)
    bad["items"][0]["fields"]["url"] = "javascript:alert(1)"
    bad["items"][1]["fields"].pop("title")
    bad["items"][2]["fields"]["url"] = bad["items"][3]["fields"]["url"]
    bad["items"][3]["metrics"] = {"citations": "many"}
    r = datareq.receive(con, req, bad, "push")
    errs = " ".join(r["errors"])
    assert r["status"] == "rejected" and "url 应为 url" in errs and "title 必填" in errs and "重复" in errs and "应为数值" in errs
    assert datareq.receive(con, req, batch(rid, "b-few", n=2), "push")["errors"][0].startswith("条目数 2 少于下限 3")
    assert "schema" in datareq.receive(con, req, dict(batch(rid, "b-schema"), schema="x"), "push")["errors"][0]
    ok = datareq.receive(con, req, batch(rid, "b-ok-1", n=8, body="长" * 2000), "push")
    assert ok["status"] == "accepted" and ok["items"] == 8 and "截断" in ok["warnings"][0]
    att = con.execute("SELECT truncated, length(content) FROM item_attachment LIMIT 1").fetchone()
    assert att[0] == 1 and att[1] <= 1024
    assert con.execute("SELECT count(*) FROM item_metric").fetchone()[0] == 8               # citations 作为字段也计入指标
    assert datareq.receive(con, req, batch(rid, "b-ok-1", n=6), "push")["replay"]           # 重放幂等
    r = datareq.receive(con, req, batch(rid, "b-drop", n=3, day="2026-11-26"), "push")
    assert r["status"] == "rejected" and "下降超过" in r["errors"][0]
    assert datareq.get(con, rid)["status"] == "delivering"


def test_file_inbox(con, monkeypatch):
    wid, req, _ = _ready(con, monkeypatch)
    d = config.load().db.parent / "inbox" / req["id"] / "b-file-1"
    d.mkdir(parents=True)
    b = batch(req["id"], "b-file-1", n=4)
    (d / "manifest.json").write_text(json.dumps({k: v for k, v in b.items() if k != "items"}), encoding="utf-8")
    (d / "items.jsonl").write_text("\n".join(json.dumps(i, ensure_ascii=False) for i in b["items"]), encoding="utf-8")
    assert datareq.scan_inbox(con) == []                                   # 没有 _READY 不处理
    (d / "_READY").write_text("", encoding="utf-8")
    got = datareq.scan_inbox(con)
    assert got[0]["status"] == "accepted" and got[0]["workspace_id"] == wid
    assert json.loads((d / "_RESULT.json").read_text(encoding="utf-8"))["items"] == 4
    assert datareq.scan_inbox(con) == []                                   # 已处理的不重复处理


# ---------------------------------------------------------------- 编排器：完整流程

def test_full_autopilot_reuse_expert(con, monkeypatch):
    wid, req, fake = _ready(con, monkeypatch)
    st = {s["step"]: s["status"] for s in autopilot.steps(con, wid)}
    assert st == {"team": "done", "module": "done", "request": "done", "data": "waiting", "trial": "pending", "live": "pending"}
    assert workspace.get(con, wid)["status"] == "waiting_data"
    assert workspace.get(con, wid)["build"]["current"]["step"] == "data"
    datareq.receive(con, req, batch(req["id"], "b-0001", n=5), "push")
    autopilot.advance(con, wid)
    st = {s["step"]: s for s in autopilot.steps(con, wid)}
    assert all(s["status"] == "done" for s in st.values()), st
    w = workspace.get(con, wid)
    assert w["status"] == "active" and w["today"]["headline"] == "今天的 RAG 重点"
    run = pipeline.runs(con, wid)[0]
    assert run["kind"] == "trial" and run["status"] == "done" and all(c["ok"] for c in run["checks"])
    assert con.execute("SELECT count(*) FROM item_card WHERE status='approved'").fetchone()[0] == 5
    assert con.execute("SELECT status FROM module_def WHERE workspace_id=?", (wid,)).fetchone()[0] == "active"
    f = pipeline.feed(con, wid)
    assert f["kind"] == "stream" and len(f["items"]) == 5 and f["focus"][0]["card"]["tagline"] == "一句话"
    assert {g["id"] for g in f["categories"]} == {"retrieval", "eval"}
    rv = con.execute("SELECT data FROM expert_review WHERE workspace_id=?", (wid,)).fetchone()[0]
    assert all(p["project"].startswith("https://example.org/p/") for p in json.loads(rv)["projects"])   # 短编号已映射回主键
    assert f["focus"][0]["spark"] == [["2026-11-25", f["focus"][0]["metrics"]["citations"]["value"]]]
    d = pipeline.item_detail(con, wid, "https://example.org/p/0")
    assert d["attachments"][0]["label"] == "正文摘录" and d["series"]["citations"] == [["2026-11-25", 10.0]]
    assert pipeline.item_detail(con, wid, "论文 0")["key"] == "https://example.org/p/0"        # 主管卡片只有标题时也能找到
    cls = [u for s, u in fake.calls if "<classify_task>" in s][0]
    assert "<categories>" in cls and "retrieval: 检索" in cls
    ctx = pipeline.data_context(con, wid)
    assert "Period 2026-11-25" in ctx and "https://example.org/p/0" in ctx
    assert "no data has been delivered" not in workspace.context_block(con, wid)


def test_hire_expert_persona(con, monkeypatch):
    fake = FakeModel(expert_mode="hire")
    wid = confirmed(con, monkeypatch, fake)
    assert workspace.get(con, wid)["team"]["experts"][0]["status"] == "pending_hire"
    autopilot.advance(con, wid)
    ex = workspace.get(con, wid)["team"]["experts"][0]
    assert ex["status"] == "active" and ex["name"] == "RAG 工程专家"
    hiring = [s for s, u in fake.calls if "<hiring_task>" in s]
    assert len(hiring) == 3
    job = json.loads(con.execute("SELECT job FROM expert WHERE id=?", (ex["id"],)).fetchone()[0])
    assert [d["stage"] for d in job["discussion"]] == ["岗位说明草稿", "候选专家回应", "定稿"]
    persona = workspace.expert_persona(con, wid)
    assert "<expert_persona" in persona and "检索评估" in persona
    req = datareq.for_workspace(con, wid)
    datareq.receive(con, req, batch(req["id"], "b-h1", n=4), "push")
    fake.calls.clear()
    autopilot.advance(con, wid)
    exp_calls = [s for s, u in fake.calls if "<daily_review_task>" in s]
    assert exp_calls and "<expert_persona" in exp_calls[0]
    other = [s for s, u in fake.calls if "<classify_task>" in s]
    assert other and "<expert_persona" not in other[0]                    # 人设只给专家


def test_trial_fails_checks_then_retry(con, monkeypatch):
    fake = FakeModel(review_ok=False)
    wid, req, _ = _ready(con, monkeypatch, fake)
    datareq.receive(con, req, batch(req["id"], "b-t1", n=4), "push")
    autopilot.advance(con, wid)
    st = {s["step"]: s for s in autopilot.steps(con, wid)}
    assert st["trial"]["status"] == "blocked" and "审校通过率" in st["trial"]["detail"]
    w = workspace.get(con, wid)
    assert w["status"] == "trial" and w["build"]["blocked"]
    fake.review_ok = True
    autopilot.retry(con, wid)
    autopilot.advance(con, wid)
    assert workspace.get(con, wid)["status"] == "active"


def test_step_failure_retries_then_blocks(con, monkeypatch):
    fake = FakeModel()
    wid = confirmed(con, monkeypatch, fake)
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: reply({"kind": "nope"}))
    for _ in range(3):
        autopilot.advance(con, wid)
    st = {s["step"]: s for s in autopilot.steps(con, wid)}
    assert st["team"]["status"] == "done" and st["module"]["status"] == "blocked"
    assert workspace.get(con, wid)["status"] == "building"


def test_due_runs(con, monkeypatch):
    wid, req, _ = _ready(con, monkeypatch)
    datareq.receive(con, req, batch(req["id"], "b-d1", n=4), "push")
    autopilot.advance(con, wid)
    assert pipeline.due_runs(con, datetime(2026, 11, 25, 12, 0)) == []         # 已试跑过这一期
    datareq.receive(con, req, batch(req["id"], "b-d2", n=4, day="2026-11-26"), "push")
    assert pipeline.due_runs(con, datetime(2026, 11, 26, 8, 0)) == []          # 不到 09:30
    assert pipeline.due_runs(con, datetime(2026, 11, 26, 9, 31)) == [wid]
    assert pipeline.due_runs(con, datetime(2026, 11, 27, 7, 0)) == [wid]       # 数据晚到：立即运行
    res = pipeline.daily(con, wid)
    assert res["ok"] and res["period"] == "2026-11-26"
    assert pipeline.due_runs(con, datetime(2026, 11, 26, 10, 0)) == []


# ---------------------------------------------------------------- 接口

def test_endpoints(tmp_root, monkeypatch, mem_keyring):  # noqa: F811
    root = make_root(tmp_root)
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setenv("EEEYSE_DB", str(root / "data" / "t.db"))
    config.load.cache_clear()
    _, c = open_db(root)
    settings.add_custom(c, None, "gw", "https://api.example.com/v1")
    settings.set_key(c, "custom-gw", SECRET)
    for role in ("concierge", "architect", "analyst", "editor", "reviewer", "expert"):
        settings.update_role(c, role, provider_id="custom-gw", model="gpt-main")
    wid, req, _ = _ready(c, monkeypatch)
    token = json.load(open(req["outbox_file"], encoding="utf-8"))["token"]
    client = TestClient(server.app, base_url="http://127.0.0.1:8770")
    H = {"X-Eeeyse-Token": server.TOKEN}
    b = client.get(f"/api/workspaces/{wid}/build").json()
    assert [s["step"] for s in b["steps"]][:3] == ["team", "module", "request"] and b["module"]["kind"] == "stream"
    assert b["request"]["id"] == req["id"] and "token" not in json.dumps(b["request"]["spec"])
    lst = client.get("/api/requests").json()["requests"]
    assert lst[0]["id"] == req["id"] and token not in json.dumps(lst)
    assert client.post(f"/api/inbox/{req['id']}", json=batch(req["id"], "b-api-1")).status_code == 403
    assert client.post(f"/api/inbox/{req['id']}", json=batch(req["id"], "b-api-1"), headers={"X-Eeeyse-Request-Token": "x"}).status_code == 403
    RT = {"X-Eeeyse-Request-Token": token}
    assert client.post(f"/api/requests/{req['id']}/status", json={"status": "accepted", "note": "接单"}, headers=RT).json()["status"] == "accepted"
    assert client.post(f"/api/requests/{req['id']}/status", json={"status": "bogus"}, headers=RT).status_code == 400
    r = client.post(f"/api/inbox/{req['id']}", json=batch(req["id"], "b-api-1"), headers=RT).json()
    assert r["status"] == "accepted" and r["items"] == 4
    assert client.post("/api/inbox/nope", json={}, headers=RT).status_code == 404
    assert client.post(f"/api/workspaces/{wid}/build/retry").status_code == 403
    assert client.post(f"/api/workspaces/{wid}/build/retry", headers=H).status_code == 200
    autopilot.advance(c, wid)
    assert client.get(f"/api/w/{wid}/feed").json()["kind"] == "stream"
    assert client.get(f"/api/w/{wid}/item", params={"key": "https://example.org/p/1"}).json()["card"]["tagline"] == "一句话"
    assert client.get(f"/api/w/{wid}/review").json()["current"]["day"] == "2026-11-25"
    assert client.get(f"/api/home?w={wid}").json()["available"] is True
    assert client.get(f"/api/w/{wid}/daily").status_code == 404                # GitHub 日报接口不适用
    config.load.cache_clear()
