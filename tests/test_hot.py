"""领域热点：来源清单、需求单与交付校验、用户线索、内部信号、聚类、热度与核实、简报、群聊上下文、研讨室、接口。模型调用全部用桩。"""
import json
import os
import re
import stat
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from eeeyse.features.chat import service as chat
from eeeyse.core import config
from eeeyse.features.hot import service as hot
from eeeyse.data.sources.github import ingest
from eeeyse import server
from eeeyse.llm import runner
from conftest import open_db
from test_report import root, snaps  # noqa: F401
from test_settings import mem_keyring  # noqa: F401

H = {"X-Eeeyse-Token": server.TOKEN}
W = "github-ai"


@pytest.fixture
def con(root, mem_keyring):  # noqa: F811
    cfg, c = open_db(root)
    ingest.ingest_all(c, cfg)
    return c


def sig(i, tag, source="Hacker News", channel=None, kind=None, title=None, **kw):
    s = {"url": f"https://example.org/{tag}/{i}", "title": title or f"[{tag}] 信号 {i}", "source": source, "summary": f"关于 {tag} 的摘要 {i}"}
    if channel:
        s["channel"] = channel
    if kind:
        s["kind"] = kind
    return dict(s, **kw)


def batch(rid, bid, day, signals):
    return {"schema": hot.BATCH_SCHEMA, "request_id": rid, "batch_id": bid, "period": day, "produced_at": day + "T09:00:00", "signals": signals}


class FakeRun:
    """按系统提示词里的任务标签返回桩结果。信号标题里的 [标签] 决定它属于哪个话题。"""

    def __init__(self):
        self.calls, self.dispute, self.withdraw = [], set(), set()

    def __call__(self, con, role, prompt, *, system="", schema=None, **kw):
        self.calls.append(SimpleNamespace(role=role, prompt=prompt, system=system, kw=kw))
        ok = lambda d: SimpleNamespace(ok=True, data=d, model="fake", latency_ms=1, errors=[])
        if "<cluster_task>" in system:
            topics = dict(re.findall(r"^(T\d+): (.+?) \(last seen", prompt, re.M))
            out = []
            for sid, title in re.findall(r"^(s\d+) \| [^|]+\| [^|]+\| (.+?) \|", prompt, re.M):
                m = re.search(r"\[([^\]]+)\]", title)
                tag = m.group(1) if m else title.strip()
                tid = next((k for k, v in topics.items() if v == tag), "")
                out.append({"signal": sid, "topic": tid, "new_title": tag, "relevance": 0.1 if tag.startswith("off") else 0.9})
            return ok({"assign": out})
        if "<topic_card_task>" in system:
            cards = []
            for block in re.split(r"\n\n(?=T\d+:)", prompt.split("<topics>\n", 1)[1]):
                k = block.split(":", 1)[0].strip()
                sids = re.findall(r"^\s+(s\d+) \|", block, re.M)
                cards.append({"topic": k, "title": block.split(":", 1)[1].split("|")[0].strip(), "one_line": "一句话", "what_happened": "发生了",
                              "why_matters": "重要", "claim": {"stated": "流传说法", "actual": "实际", "who": "谁", "method": "方法", "missing": "还差"},
                              "evidence": sids[:2] + ["s999"]})
            return ok({"topics": cards})
        if "<topic_review_task>" in system:
            cards = json.loads(prompt.split("<cards>\n", 1)[1].split("\n</cards>")[0])
            return ok({"verdicts": [{"topic": c["topic"], "ok": c["title"] not in self.withdraw, "issues": [] if c["title"] not in self.withdraw else ["数字无出处"],
                                     "verify": "disputed" if c["title"] in self.dispute else "ok"} for c in cards]})
        if "<hot_comment_task>" in system:
            keys = re.findall(r'"topic": "(T\d+)"', prompt)
            return ok({"headline": "今天的重点是 A", "comments": [{"topic": k, "credibility": "可信", "meaning": "意味", "for_you": "和你有关"} for k in keys]})
        raise AssertionError(system[:80])


# ---------------------------------------------------------------- 来源清单与需求单

def test_sources_and_request(con):
    hot.ensure(con, W)
    src = hot.sources(con, W)
    assert len(src) == 20 and [s["tier"] for s in src].count(1) == 9 and sum(s["internal"] for s in src) == 1
    req = hot.issue(con, W)
    assert hot.issue(con, W)["id"] == req["id"]                                          # 幂等
    path = req["outbox_file"]
    if os.name != "nt":                     # Windows 没有 POSIX 权限位，文件靠用户目录的 NTFS 权限保护
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    spec = json.load(open(path, encoding="utf-8"))
    assert spec["schema"] == hot.REQUEST_SCHEMA and len(spec["sources"]) == 19 and "github" not in [s["channel"] for s in spec["sources"]]
    assert spec["delivery"]["push"]["url"].endswith(f"/api/hot/inbox/{req['id']}")
    row = con.execute("SELECT token_hash, spec FROM hot_request").fetchone()
    assert spec["token"] not in row["token_hash"] and spec["token"] not in row["spec"]
    hot.check_token(con, req["id"], spec["token"])
    hot.set_source(con, W, "x-researchers", False)                                      # 改清单：重写需求单、换令牌
    spec2 = json.load(open(path, encoding="utf-8"))
    assert len(spec2["sources"]) == 18 and spec2["token"] != spec["token"]
    with pytest.raises(PermissionError):
        hot.check_token(con, req["id"], spec["token"])
    assert len(hot.add_source(con, W, "Papers 周刊", 2, "media", "https://example.org")) == 21
    with pytest.raises(hot.HotError):
        hot.add_source(con, W, "x", 9, "media")
    # 其他任务从空清单开始
    con.execute("INSERT INTO workspace(id, title, status, created_at, updated_at) VALUES ('w-x','x','active','t','t')")
    hot.ensure(con, "w-x")
    assert hot.sources(con, "w-x") == []


def test_batch_validation_tiers_and_replay(con):
    req = hot.check_token(con, hot.issue(con, W)["id"], json.load(open(hot.request(con, W)["outbox_file"], encoding="utf-8"))["token"])
    bad = batch(req["id"], "b-bad1", "2026-11-25", [sig(1, "A", url="ftp://x"), {"url": "https://a.org/1", "title": "t"},
                                                    sig(2, "A", kind="tweet"), sig(3, "A"), sig(3, "A")])
    r = hot.receive(con, req, bad, "push")
    errs = " ".join(r["errors"])
    assert r["status"] == "rejected" and "url 应为" in errs and "source 必填" in errs and "kind 只能是" in errs and "重复" in errs
    assert hot.receive(con, req, dict(batch(req["id"], "b-x2", "nope", [sig(1, "A")]), schema="x"), "push")["status"] == "rejected"
    good = batch(req["id"], "b-ok-1", "2026-11-25", [sig(1, "A", source="arXiv", channel="arxiv"), sig(2, "A", source="Anthropic"),
                                                     sig(3, "A", source="某博客"), sig(4, "A", excerpt="长" * 3000)])
    r = hot.receive(con, req, good, "push")
    assert r["status"] == "accepted" and r["signals"] == 4
    tiers = {x["source"]: (x["tier"], x["listed"]) for x in hot.signals_of_day(con, W, "2026-11-25")}
    assert tiers == {"arXiv": (1, True), "Anthropic": (1, True), "某博客": (3, False), "Hacker News": (3, True)}
    ex = con.execute("SELECT excerpt FROM signal WHERE url LIKE '%/4'").fetchone()[0]
    assert len(ex.encode()) <= 4096
    assert hot.receive(con, req, good, "push")["replay"]
    r = hot.receive(con, req, batch(req["id"], "b-ok-2", "2026-11-25", [sig(1, "A"), sig(9, "B")]), "push")
    assert r["signals"] == 1 and r["duplicates"] == 1


def test_file_inbox(con):
    req = hot.issue(con, W)
    d = os.path.join(os.path.dirname(req["outbox_file"]), "..", "inbox", req["id"], "b-file-1")
    os.makedirs(d)
    m = batch(req["id"], "b-file-1", "2026-11-25", [])
    m.pop("signals")
    open(os.path.join(d, "manifest.json"), "w", encoding="utf-8").write(json.dumps(m))
    open(os.path.join(d, "signals.jsonl"), "w", encoding="utf-8").write("\n".join(json.dumps(sig(i, "F")) for i in range(3)))
    assert hot.scan_inbox(con) == []                                                    # 没有 _READY 不处理
    open(os.path.join(d, "_READY"), "w", encoding="utf-8").write("")
    got = hot.scan_inbox(con)
    assert got[0]["status"] == "accepted" and got[0]["signals"] == 3 and os.path.exists(os.path.join(d, "_RESULT.json"))
    assert hot.scan_inbox(con) == []


def test_user_tip_and_internal_signals(con):
    s = hot.add_user_signal(con, W, "有人说 AI 验证了某个猜想", "朋友转发", "只有一张截图", day="2026-11-25")
    assert s["url"] is None and s["origin"] == "user" and s["tier"] == 3
    with pytest.raises(hot.HotError, match="提交过"):
        hot.add_user_signal(con, W, "有人说 AI 验证了某个猜想", "朋友转发", "只有一张截图", day="2026-11-25")
    with pytest.raises(hot.HotError, match="http"):
        hot.add_user_signal(con, W, "x", "", "", url="javascript:alert(1)")
    assert hot.internal_signals(con, W, "2026-11-25") == 3                               # a/fast、d/new、b/slow 有增长
    assert hot.internal_signals(con, W, "2026-11-25") == 0                               # 幂等
    gh = [x for x in hot.signals_of_day(con, W, "2026-11-25") if x["origin"] == "internal"]
    assert gh[0]["tier"] == 4 and gh[0]["kind"] == "repo" and gh[0]["metrics"]["delta"] == 100
    assert any(x["summary"] == "很快的框架" for x in gh)                                   # 速读卡的一句话
    assert hot.internal_signals(con, W, "2026-11-23") == 0                               # 当天没有快照


def test_heat_is_deterministic():
    rows = [{"period": "2026-11-25", "source": "arXiv", "tier": 1}, {"period": "2026-11-25", "source": "ArXiv ", "tier": 1},
            {"period": "2026-11-24", "source": "HN", "tier": 3}, {"period": "2026-11-20", "source": "Reuters", "tier": 2}]
    h, d = hot.heat(rows, "2026-11-25", 1.0)
    # 同一发布方只算一次（3 + 1×0.5）；5 天前的不算；增速 = 今天 2 条 / max(1, 前 3 天日均 1/3) = 2
    assert d == {"resonance": 3.5, "sources": 2, "today": 2, "growth": 2.0} and h == 30.3      # 10×3.5×(0.6+0.4×2/3)×1
    h2, _ = hot.heat(rows, "2026-11-25", 0.0)
    assert h2 == 15.2


# ---------------------------------------------------------------- 简报

def _deliver(con, day, signals, bid):
    req = hot.check_token(con, hot.issue(con, W)["id"], json.load(open(hot.request(con, W)["outbox_file"], encoding="utf-8"))["token"])
    assert hot.receive(con, req, batch(req["id"], bid, day, signals), "push")["status"] == "accepted"


def test_brief_two_days(con):
    fake = FakeRun()
    _deliver(con, "2026-11-24", [sig(1, "A", source="arXiv", channel="arxiv"), sig(2, "A", source="Hacker News"),
                                 sig(3, "B", source="知乎"), sig(4, "offtopic", source="知乎")], "b-d1-1")
    b = hot.build(con, W, "2026-11-24", run=fake)
    titles = [t["title"] for t in b["topics"]]
    assert "offtopic" not in titles                                                      # 相关性低于 0.3
    a = next(t for t in b["topics"] if t["title"] == "A")
    assert a["verify"] == "primary" and a["lifecycle"] == "new" and "含 1 个一手出处" in a["reason"]
    assert a["card"]["claim"]["actual"] == "实际" and "s999" not in a["card"]["evidence"]   # 不存在的引用被去掉
    assert a["comment"]["for_you"] == "和你有关" and b["headline"] == "今天的重点是 A"
    assert [t["verify"] for t in b["topics"]][-1] == "relayed"                            # 仅有转述排在后面
    assert [c.role for c in fake.calls] == ["analyst", "editor", "reviewer", "expert"]
    assert "<topics>" in fake.calls[1].prompt and "excerpt" not in fake.calls[0].prompt
    # 第二天：A 有人质疑（审校判为有争议 → 反转），B 升温，审校撤回 B 的话题卡，GitHub 内部信号进来
    fake.dispute, fake.withdraw = {"A"}, {"B"}
    _deliver(con, "2026-11-25", [sig(5, "A", source="Reuters", channel="reuters"), sig(6, "B", source="arXiv", channel="arxiv"),
                                 sig(7, "B", source="Hacker News"), sig(8, "B", source="机器之心")], "b-d2-1")
    b2 = hot.build(con, W, "2026-11-25", run=fake)
    t2 = {t["title"]: t for t in b2["topics"]}
    assert t2["A"]["verify"] == "disputed" and t2["A"]["lifecycle"] == "reversed"
    assert t2["B"]["lifecycle"] == "rising" and t2["B"]["verify"] == "primary"
    assert t2["B"]["card"] is None and t2["B"]["review"]["issues"] == ["数字无出处"] and t2["B"]["sources"]
    assert "a/fast" in t2 and t2["a/fast"]["verify"] == "relayed"                         # 内部信号：只有榜单，不算一手
    assert len(t2["B"]["series"]) == 2
    assert hot.brief(con, W, "2026-11-24")["topics"][0]["title"] == "A"                   # 往期简报不变
    assert hot.state(con, W)["days"] == ["2026-11-25", "2026-11-24"]
    # 已有话题被并入，而不是重开
    assert con.execute("SELECT count(*) FROM topic WHERE title='A'").fetchone()[0] == 1
    # 群聊上下文
    ctx = hot.context_text(con, W)
    assert '<hot_topics day="2026-11-25">' in ctx and "A | 有争议 | 反转" in ctx
    m = chat.post_user(con, "今天有什么热点？", W)["message"]
    assert "<hot_topics" in chat.build_prompt(con, "concierge", m["id"], W)
    # 开研讨室
    tid = t2["a/fast"]["topic_id"]
    room = hot.open_room(con, W, tid, "2026-11-25")
    assert room["title"].startswith("热点研讨：") and "流传说法" in room["question"]
    kinds = [x["kind"] for x in room["materials"]]
    assert "note" in kinds and [x["ref"] for x in room["materials"] if x["kind"] == "item"] == ["a/fast"]


def test_empty_brief_and_lock(con):
    b = hot.build(con, W, "2026-11-23", run=FakeRun())
    assert b["topics"] == [] and "还没有可报道" in b["note"]
    lk = hot._lock(W)
    lk.acquire()
    try:
        with pytest.raises(hot.HotError, match="正在生成"):
            hot.build(con, W, "2026-11-23", run=FakeRun())
        assert hot.state(con, W)["generating"]
    finally:
        lk.release()


def test_no_model_is_reported(con):
    _deliver(con, "2026-11-25", [sig(1, "A")], "b-nomodel")
    with pytest.raises(hot.HotError, match="没有可用的模型"):
        hot.build(con, W, "2026-11-25")


def test_due(con):
    hot.ensure(con, W)
    assert hot.due(con, datetime(2026, 11, 25, 9, 0)) == []                              # 10 点前不跑
    assert hot.due(con, datetime(2026, 11, 25, 11, 0)) == [W]                            # 1 号任务当天有快照
    assert hot.due(con, datetime(2026, 11, 23, 11, 0)) == []                             # 没快照、没信号
    hot.build(con, W, "2026-11-25", run=FakeRun())
    assert hot.due(con, datetime(2026, 11, 25, 11, 0)) == []                             # 已有简报


# ---------------------------------------------------------------- 接口

def test_endpoints(root, monkeypatch, mem_keyring):  # noqa: F811
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setenv("EEEYSE_DB", str(root / "data" / "t.db"))
    config.load.cache_clear()
    cfg, c = open_db(root)
    ingest.ingest_all(c, cfg)
    client = TestClient(server.app, base_url="http://127.0.0.1:8770")
    st = client.get(f"/api/w/{W}/hot").json()
    assert st["brief"] is None and len(st["sources"]) == 20 and st["request"] is None and st["is_main"]
    assert client.get("/api/w/nope/hot").status_code == 404
    assert client.post(f"/api/w/{W}/hot/request").status_code == 403
    req = client.post(f"/api/w/{W}/hot/request", headers=H).json()
    token = json.load(open(req["outbox_file"], encoding="utf-8"))["token"]
    b = batch(req["id"], "b-api-1", "2026-11-25", [sig(1, "A", source="arXiv")])
    assert client.post(f"/api/hot/inbox/{req['id']}", json=b).status_code == 403
    assert client.post(f"/api/hot/inbox/{req['id']}", json=b, headers={"X-Eeeyse-Request-Token": "x"}).status_code == 403
    r = client.post(f"/api/hot/inbox/{req['id']}", json=b, headers={"X-Eeeyse-Request-Token": token}).json()
    assert r["status"] == "accepted" and r["signals"] == 1
    assert client.post("/api/hot/inbox/hreq-nope", json=b, headers={"X-Eeeyse-Request-Token": token}).status_code == 404
    assert client.post(f"/api/w/{W}/hot/signals", json={"title": "线索"}, headers=H).json()["signal"]["origin"] == "user"
    assert client.post(f"/api/w/{W}/hot/sources/hn", json={"enabled": False}, headers=H).json()["sources"][13]["enabled"] is False
    assert client.post(f"/api/w/{W}/hot/generate", headers=H).json() == {"started": False}   # 测试里 EEEYSE_AUTOPILOT=off
    monkeypatch.setattr(runner, "run", FakeRun())
    hot.build(c, W, "2026-11-25")
    st = client.get(f"/api/w/{W}/hot", params={"day": "2026-11-25"}).json()
    tid = st["brief"]["topics"][0]["topic_id"]
    room = client.post(f"/api/w/{W}/hot/topics/{tid}/room", params={"day": "2026-11-25"}, headers=H).json()
    assert room["id"].startswith("r-")
    assert client.post(f"/api/w/{W}/hot/topics/99999/room", headers=H).status_code == 404
    assert len(client.get(f"/api/w/{W}/hot/signals", params={"day": "2026-11-25"}).json()["signals"]) >= 2
    html = client.get(f"/w/{W}").text
    assert 'data-tab="hot"' in html and "/static/hot.js" in html
    config.load.cache_clear()
