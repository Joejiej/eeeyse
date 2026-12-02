import json

import pytest
from fastapi.testclient import TestClient

from eeeyse.core import config
from eeeyse.features.home import service as home
from eeeyse.data.sources.github import ingest
from eeeyse import server
from eeeyse.llm import settings
from eeeyse.llm import client as llm
from conftest import make_root, open_db
from test_ingest import repo, snap
from test_settings import SECRET, mem_keyring  # noqa: F401

PAGE = {"headline": "a/fast 今日领涨", "lead": "一句导语。", "sections": [
    {"title": "今日数字", "size": "wide", "blocks": [{"type": "stats", "items": [{"label": "最高增长", "value": "+90", "tone": "up"}]}]},
    {"title": "重点", "size": "half", "blocks": [{"type": "cards", "items": [{"title": "a/fast", "url": "https://github.com/a/fast"}]}]},
    {"title": "空的", "size": "third", "blocks": [{"type": "video"}]},
    {"title": "追问", "size": "giant", "blocks": [{"type": "actions", "items": [{"label": "问", "prompt": "@分析 为什么？"}]}]},
]}


VALID = {**PAGE, "sections": [PAGE["sections"][0], PAGE["sections"][1]]}


def reply(obj):
    return {"choices": [{"message": {"content": json.dumps(obj, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 400}}


def _root(tmp_root):
    root = make_root(tmp_root, {
        "2026-01-01.json": snap("2026-01-01", [repo("a/fast", 100), repo("b/slow", 500, cat="model")]),
        "2026-01-02.json": snap("2026-01-02", [repo("a/fast", 190), repo("b/slow", 505, cat="model")]),
    })
    (root / "data" / "summaries.json").write_text(json.dumps({"a/fast": {"tagline": "很快的框架"}}), encoding="utf-8")
    return root


@pytest.fixture
def con(tmp_root, mem_keyring):  # noqa: F811
    cfg, c = open_db(_root(tmp_root))
    ingest.ingest_all(c, cfg)
    return c


def _model(c):
    settings.add_custom(c, None, "gw", "https://api.example.com/v1")
    settings.set_key(c, "custom-gw", SECRET)
    settings.update_role(c, "concierge", provider_id="custom-gw", model="gpt-main")


def test_fallback_from_data(con):
    st = home.state(con)
    assert st["stale"] and st["current"] is None and not st["has_model"] and st["snapshot_day"] == "2026-01-02"
    fb = st["fallback"]
    assert fb["headline"] == "a/fast 今日领涨"
    stats = fb["sections"][0]["blocks"][0]
    assert stats["type"] == "stats" and any(i["value"] == "+90" for i in stats["items"])
    cards = fb["sections"][1]["blocks"][0]["items"]
    assert cards[0]["title"] == "a/fast" and cards[0]["subtitle"] == "很快的框架"
    assert fb["sections"][-1]["blocks"][0]["type"] == "actions"


def test_fallback_without_snapshot(tmp_root, mem_keyring):  # noqa: F811
    _, c = open_db(make_root(tmp_root))
    fb = home.state(c)["fallback"]
    assert fb["headline"] == "还没有导入数据" and len(fb["sections"]) == 2


def test_sanitize_page():
    p = home.sanitize(PAGE)
    assert [s["title"] for s in p["sections"]] == ["今日数字", "重点", "追问"]        # 空 section 丢弃
    assert p["sections"][2]["size"] == "half"                                        # 未知尺寸 → half
    assert home.sanitize({"headline": "x", "sections": PAGE["sections"][:1]}) is None  # 少于 2 个 section
    assert home.sanitize("nope") is None


def test_generate_stores_and_prompt(con, monkeypatch):
    _model(con)
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append((body, timeout)) or reply(VALID))
    cur = home.generate(con)
    assert cur["snapshot_day"] == "2026-01-02" and cur["role_name"] == "主管" and cur["meta"]["model"] == "gpt-main"
    assert cur["page"]["headline"] == "a/fast 今日领涨"
    body, timeout = seen[0]
    sys_msg, user_msg = body["messages"][0]["content"], body["messages"][1]["content"]
    assert timeout == 240 and "<home_page_task>" in sys_msg and "<output_contract>" in sys_msg
    assert "<data_context>" in user_msg and "Categories:" in user_msg and "+90" in user_msg
    st = home.state(con)
    assert not st["stale"] and st["fallback"] is None and st["current"]["id"] == cur["id"]
    assert con.execute("SELECT purpose FROM llm_call ORDER BY id DESC LIMIT 1").fetchone()[0] == "home"


def test_generate_errors_and_lock(con, monkeypatch):
    with pytest.raises(home.HomeError, match="没有可用的模型"):
        home.generate(con)
    _model(con)
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: reply({"headline": "x", "lead": "", "sections": []}))
    with pytest.raises(home.HomeError):
        home.generate(con)
    assert home.latest(con) is None
    assert home._lock.acquire(blocking=False)
    try:
        with pytest.raises(home.HomeError, match="正在生成"):
            home.generate(con)
        assert home.state(con)["generating"]
    finally:
        home._lock.release()


def test_endpoints(tmp_root, monkeypatch, mem_keyring):  # noqa: F811
    root = _root(tmp_root)
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setenv("EEEYSE_DB", str(root / "data" / "t.db"))
    config.load.cache_clear()
    cfg, c = open_db(root)
    ingest.ingest_all(c, cfg)
    client = TestClient(server.app, base_url="http://127.0.0.1:8770")
    d = client.get("/api/home").json()
    assert d["stale"] and d["fallback"]["headline"]
    assert client.post("/api/home/generate").status_code == 403
    r = client.post("/api/home/generate", headers={"X-Eeeyse-Token": server.TOKEN})
    assert r.status_code == 400 and "模型" in r.json()["detail"]
    html = client.get("/w/github-ai").text
    assert 'id="home"' in html and "/static/genui.js" in html
    assert client.get("/api/home?w=nope").status_code == 404
    config.load.cache_clear()
