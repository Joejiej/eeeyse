import json

import pytest
from fastapi.testclient import TestClient

from eeeyse.core import config
from eeeyse.data.sources.github import ingest
from eeeyse.data.sources.github import periods
from eeeyse.data.sources.github import readme
from eeeyse.features.daily import report
from eeeyse.features.daily import review
from eeeyse import server
from eeeyse.llm import settings
from eeeyse.llm import client as llm
from conftest import make_root, open_db
from test_ingest import repo, snap
from test_settings import SECRET, mem_keyring  # noqa: F401

RULES = {"exclude": {"c/noise": "噪声"}, "category_overrides": {"b/slow": "model"}}


def snaps():
    return {
        "2026-11-22.json": snap("2026-11-22", [repo("a/fast", 100, created_at="2026-01-01T00:00:00Z"), repo("b/slow", 500),
                                               repo("c/noise", 900)], captured="2026-11-22T09:30:00+08:00"),
        "2026-11-24.json": snap("2026-11-24", [repo("a/fast", 190, created_at="2026-01-01T00:00:00Z"), repo("b/slow", 505),
                                               repo("c/noise", 990), repo("d/new", 60, cat="semi", created_at="2026-11-23T00:00:00Z")],
                                captured="2026-11-24T09:30:00+08:00"),
        "2026-11-25.json": snap("2026-11-25", [repo("a/fast", 260, created_at="2026-01-01T00:00:00Z"), repo("b/slow", 509),
                                               repo("c/noise", 1100), repo("d/new", 160, cat="semi", created_at="2026-11-23T00:00:00Z")],
                                captured="2026-11-25T09:30:00+08:00"),
    }


@pytest.fixture
def root(tmp_root):
    r = make_root(tmp_root, snaps(), legacy=RULES)
    (r / "data" / "summaries.json").write_text(json.dumps({
        "a/fast": {"tagline": "很快的框架", "what": "做什么", "highlights": ["亮点一", "亮点二"], "audience": "开发者", "caution": "注意"}}),
        encoding="utf-8")
    (r / "data" / "summaries.en.json").write_text(json.dumps({"a/fast": {"tagline": "A fast framework"}}), encoding="utf-8")
    (r / "data" / "readmes").mkdir()
    (r / "data" / "readmes" / "a__fast.md").write_text("# Fast\n\n**bold** [doc](docs/x.md) <script>x</script>\n", encoding="utf-8")
    return r


@pytest.fixture
def con(root, mem_keyring):  # noqa: F811
    cfg, c = open_db(root)
    ingest.ingest_all(c, cfg)
    return c


def test_periods_match_raw_snapshot_logic(root, con):
    """数据库还原的快照 + 移植的口径 = 直接用原始快照 JSON + 人工规则算出的结果。"""
    raw = [json.loads((root / "data" / "snapshots" / n).read_text(encoding="utf-8")) for n in sorted(snaps())]
    dbs = periods.snapshots_from_db(con)
    assert [s["date"] for s in dbs] == ["2026-11-22", "2026-11-24", "2026-11-25"]
    assert all(r["full_name"] != "c/noise" for s in dbs for r in s["repos"])               # 排除规则已应用
    for kind in ("week", "month"):
        for d in periods.periods_to_build(kind, raw):
            a, b = periods.compute_period(kind, d, raw, RULES), periods.compute_period(kind, d, dbs)
            for key in ("status", "baseline_date", "total_delta", "newcomers_total", "streak", "partial", "calendar"):
                assert a[key] == b[key], (kind, a["label"], key)
            for key in ("growth", "top", "newcomers"):
                assert [(r["full_name"], r.get("delta"), r.get("move"), r["category"]) for r in a[key]] == \
                       [(r["full_name"], r.get("delta"), r.get("move"), r["category"]) for r in b[key]]


def test_daily_cards_and_periods(con):
    d = report.daily(con)
    assert d["date"] == "2026-11-25" and d["days"] == ["2026-11-22", "2026-11-24", "2026-11-25"]
    assert d["growth"][0]["full_name"] == "d/new" and d["growth"][0]["delta"] == 100
    assert d["cards"]["a/fast"] == {"card": {"tagline": "很快的框架", "what": "做什么", "highlights": ["亮点一", "亮点二"],
                                             "audience": "开发者", "caution": "注意"}, "readme": True}
    assert d["cards"]["b/slow"] == {"card": None, "readme": False} and "c/noise" not in d["cards"]
    assert d["series"]["a/fast"] == [["2026-11-22", 100], ["2026-11-24", 190], ["2026-11-25", 260]]
    assert d["issue"] == 3 and d["data_start"] == "2026-11-22" and d["prev_day"] == "2026-11-24" and d["next_day"] is None
    assert d["has_moves"] and d["top"][0]["move"] == 0 and d["pool"] == 3                 # c/noise 被排除
    assert d["cat_delta"] == {"model": 4, "agent": 70, "semi": 100} and d["briefs"] == 1
    labels = [o["label"] for o in d["observations"]]
    assert labels[0] == "头部集中度" and "分类动量" in labels and labels[-1] == "留意"
    assert any(m["label"] == "速读卡" for m in d["method"])
    first = report.daily(con, "2026-11-22")
    assert first["prev_day"] is None and first["next_day"] == "2026-11-24" and not first["has_moves"]
    assert report.daily(con, "2026-11-24")["date"] == "2026-11-24"
    with pytest.raises(report.ReportError):
        report.daily(con, "2020-01-01")
    idx = report.period_index(con)
    w48 = next(i for i in idx["week"] if i["label"] == "2026-W48")
    assert w48["current"] and w48["status"] == "ok"
    assert next(i for i in idx["week"] if i["label"] == "2026-W47")["default"]
    p = report.period(con, "week-2026-W48")
    assert p["baseline_date"] == "2026-11-22" and p["growth"][0]["full_name"] == "a/fast" and p["growth"][0]["delta"] == 160
    assert [r["full_name"] for r in p["newcomers"]] == ["d/new"] and "a/fast" in p["cards"]
    obs = {o["label"]: o["text"] for o in p["observations"]}
    assert "a/fast" in obs["最大赢家"] and "新星" in obs and "留意" in obs and p["method"][0]["label"] == "周期"
    assert report.period(con, "month-2026-11")["status"] in ("ok", "accumulating")
    for bad in ("week-1999-W01", "nonsense", "year-2026"):
        with pytest.raises(report.ReportError):
            report.period(con, bad)


def test_repo_detail_and_readme_safety(con, root):
    r = report.repo(con, "a/fast")
    assert [s["stars"] for s in r["series"]] == [100, 190, 260] and r["card_en"] == {"tagline": "A fast framework"}
    assert r["latest"]["stars"] == 260 and r["latest"]["delta"] == 70 and r["latest"]["growth_pct"] == 36.84
    assert r["latest"]["baseline_day"] == "2026-11-24" and r["category_label"] == "Agent / 工具"
    h = r["readme"]["html"]
    assert "<h1>Fast</h1>" in h and "<strong>bold</strong>" in h and "&lt;script&gt;" in h
    assert 'href="https://github.com/a/fast/blob/HEAD/docs/x.md"' in h
    assert report.repo(con, "b/slow")["readme"] is None
    assert readme.path(root / "data" / "readmes", "../../etc/passwd") is None
    with pytest.raises(report.ReportError):
        report.repo(con, "zz/zz")


REVIEW = {"headline": "今天的重点是快框架", "projects": [
    {"project": "a/fast", "verdict": "值得投入", "prospects": "前景", "flaws": "缺陷", "fit": "开发者", "confidence": "高",
     "evidence": ["2026-11-25 快照：今日 +70 星"], "change": "新评"},
    {"project": "d/new", "verdict": "观望", "prospects": "p", "flaws": "f", "fit": "x", "confidence": "低", "evidence": ["e"], "change": "新评"},
    {"project": "ghost/repo", "verdict": "谨慎", "prospects": "p", "flaws": "f", "fit": "x", "confidence": "中", "evidence": ["e"], "change": "新评"}],
    "combos": [{"projects": ["a/fast", "d/new"], "combo": "c", "enables": "e", "caveats": "k", "evidence": ["e"]}],
    "insights": [{"title": "t", "insight": "i", "explain": "x", "evidence": ["e"]}],
    "for_you": [{"suggestion": "试试 a/fast", "why_you": "画像：学习目标", "effort": "小", "evidence": ["e"]}]}


def reply(obj):
    return {"choices": [{"message": {"content": json.dumps(obj, ensure_ascii=False)}}], "usage": {"prompt_tokens": 900, "completion_tokens": 700}}


def test_expert_review(con, monkeypatch):
    with pytest.raises(review.ReviewError, match="没有可用的模型"):
        review.generate(con, "github-ai")
    settings.add_custom(con, None, "gw", "https://api.example.com/v1")
    settings.set_key(con, "custom-gw", SECRET)
    settings.update_role(con, "expert", provider_id="custom-gw", model="gpt-x")
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append((body, timeout)) or reply(REVIEW))
    cur = review.generate(con, "github-ai")
    r = cur["review"]
    assert cur["day"] == "2026-11-25" and cur["expert_id"] == "ai-agent"
    assert [p["project"] for p in r["projects"]] == ["a/fast", "d/new"]               # 不在候选里的被丢弃
    body, timeout = seen[0]
    sys_msg, user_msg = body["messages"][0]["content"], body["messages"][1]["content"]
    assert timeout == 300 and "<daily_review_task>" in sys_msg and "<work_task>" in sys_msg
    assert "<candidates>" in user_msg and "速读卡：很快的框架" in user_msg and "None — this is the first review" in user_msg
    st = review.state(con, "github-ai")
    assert not st["stale"] and st["expert"]["id"] == "ai-agent" and st["has_model"]
    # 第二次：带上上一份日评，用于「与上次相比」
    con.execute("UPDATE expert_review SET day='2026-11-24'")
    review.generate(con, "github-ai")
    assert 'previous_review day="2026-11-24"' in seen[1][0]["messages"][1]["content"]
    assert "a/fast: 值得投入" in seen[1][0]["messages"][1]["content"]
    assert [h["day"] for h in review.history(con, "github-ai", "a/fast")] == ["2026-11-25", "2026-11-24"]
    assert review.sanitize({"projects": [{"project": "ghost/x"}]}, {"a/fast"}) is None


def test_endpoints(root, monkeypatch, mem_keyring):  # noqa: F811
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setenv("EEEYSE_DB", str(root / "data" / "t.db"))
    config.load.cache_clear()
    cfg, c = open_db(root)
    ingest.ingest_all(c, cfg)
    client = TestClient(server.app, base_url="http://127.0.0.1:8770")
    assert client.get("/api/w/github-ai/daily").json()["date"] == "2026-11-25"
    assert client.get("/api/w/github-ai/daily?day=2020-01-01").status_code == 404
    assert "week" in client.get("/api/w/github-ai/periods").json()
    assert client.get("/api/w/github-ai/period/week-2026-W48").json()["label"] == "2026-W48"
    d = client.get("/api/w/github-ai/repo", params={"name": "a/fast"}).json()
    assert d["readme"] and d["reviews"] == []
    assert client.get("/api/w/github-ai/review").json()["current"] is None
    assert client.post("/api/w/github-ai/review/generate").status_code == 403
    assert client.get("/api/w/nope/daily").status_code == 404
    c.execute("INSERT INTO workspace(id, title, status, created_at, updated_at) VALUES ('w-x','x','waiting_data','t','t')")
    c.commit()
    r = client.get("/api/w/w-x/daily")
    assert r.status_code == 404 and "还没有日报" in r.json()["detail"]
    html = client.get("/w/github-ai").text
    assert "/static/report.js" in html and 'class="back"' in html and 'data-tab="daily"' in html
    config.load.cache_clear()


def test_review_generate_without_snapshots(tmp_root, monkeypatch, mem_keyring):  # noqa: F811
    """新装、数据还没到位时请求专家日评：返回 404 与原因，而不是 500。"""
    root = make_root(tmp_root)
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setenv("EEEYSE_DB", str(root / "data" / "t.db"))
    config.load.cache_clear()
    client = TestClient(server.app, base_url="http://127.0.0.1:8770")
    r = client.post("/api/w/github-ai/review/generate", headers={"X-Eeeyse-Token": server.TOKEN})
    assert r.status_code == 404 and "没有快照" in r.json()["detail"]
    config.load.cache_clear()
