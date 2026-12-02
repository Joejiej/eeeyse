import json
import pytest
from fastapi.testclient import TestClient

from eeeyse.core import config
from eeeyse import server
from conftest import make_root
from test_settings import MemKeyring, SECRET  # noqa: F401
import keyring


@pytest.fixture
def client(tmp_root, monkeypatch):
    root = make_root(tmp_root)
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setenv("EEEYSE_DB", str(root / "data" / "t.db"))
    config.load.cache_clear()
    old = keyring.get_keyring()
    keyring.set_keyring(MemKeyring())
    yield TestClient(server.app, base_url="http://127.0.0.1:8770")
    keyring.set_keyring(old)
    config.load.cache_clear()


H = {"X-Eeeyse-Token": server.TOKEN}


def test_page_has_token_and_csp(client):
    r = client.get("/settings")
    assert r.status_code == 200 and server.TOKEN in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_host_guard(client):
    r = client.get("/api/settings", headers={"Host": "evil.example.com"})
    assert r.status_code == 403


def test_writes_need_token(client):
    assert client.put("/api/providers/openai/key", json={"key": SECRET}).status_code == 403
    assert client.put("/api/providers/openai/key", json={"key": SECRET},
                      headers={"X-Eeeyse-Token": "wrong"}).status_code == 403


def test_key_roundtrip_never_returns_plaintext(client):
    r = client.put("/api/providers/openai/key", json={"key": SECRET}, headers=H)
    assert r.status_code == 200 and SECRET not in r.text
    p = next(p for p in r.json()["providers"] if p["id"] == "openai")
    assert p["key_set"] and p["key_hint"] == "…abcd"
    assert SECRET not in client.get("/api/settings").text


def test_validation_errors_are_400(client):
    r = client.put("/api/roles/embedding", json={"provider_id": "openai", "model": "x"}, headers=H)
    assert r.status_code == 400 and "Ollama" in r.json()["detail"]


def test_add_custom_without_id(client):
    r = client.post("/api/providers", json={"label": "我的网关", "base_url": "https://gw.example.com/v1"}, headers=H)
    assert r.status_code == 200 and r.json()["added"] == "custom-gw"
    assert any(p["id"] == "custom-gw" for p in r.json()["providers"])
    r = client.post("/api/providers", json={"label": "x", "base_url": "http://gw.example.com"}, headers=H)
    assert r.status_code == 400 and "https" in r.json()["detail"]


def test_ui_is_separate_from_daily_report(client):
    """eeeyse 只服务自己的页面：不挂载日报，导航里不出现 /reports。"""
    assert client.get("/reports/index.html").status_code == 404
    for path in ("/", "/system", "/settings"):
        html = client.get(path).text
        assert "/reports" not in html
        assert 'href="/"' in html and 'href="/settings"' in html
    assert client.get("/static/app.css").status_code == 200


def test_overview(client):
    d = client.get("/api/overview").json()
    m = d["modules"][0]
    assert m["id"] == "github-ai" and m["daily_url"].startswith("http://127.0.0.1:8765")
    assert d["models"]["roles_total"] == 9 and len(d["runtimes"]) == 3


def test_role_test_endpoints(client, monkeypatch):
    from eeeyse.llm import client as llm
    monkeypatch.setattr(llm, "post_json", lambda *a, **k: {"choices": [{"message": {"content": "OK"}}]})
    client.post("/api/providers", json={"label": "gw", "base_url": "https://gw.example.com/v1"}, headers=H)
    client.put("/api/providers/custom-gw/key", json={"key": SECRET}, headers=H)
    client.put("/api/roles/editor", json={"provider_id": "custom-gw", "model": "gpt-x"}, headers=H)
    assert client.post("/api/roles/editor/test").status_code == 403          # 需要令牌
    r = client.post("/api/roles/editor/test", headers=H).json()
    assert r["main"]["ok"] and SECRET not in json.dumps(r)
    all_ = client.post("/api/roles/test", json={}, headers=H).json()["results"]
    assert "editor" in [x["role"] for x in all_]


def test_usage_and_ask_endpoints(client, monkeypatch):
    from eeeyse.llm import client as llm
    monkeypatch.setattr(llm, "post_json", lambda *a, **k: {"choices": [{"message": {"content": "答复"}}],
                                                           "usage": {"prompt_tokens": 5, "completion_tokens": 2}})
    client.post("/api/providers", json={"label": "gw", "base_url": "https://gw.example.com/v1"}, headers=H)
    client.put("/api/providers/custom-gw/key", json={"key": SECRET}, headers=H)
    client.put("/api/roles/editor", json={"provider_id": "custom-gw", "model": "gpt-x"}, headers=H)
    assert client.post("/api/agents/ask", json={"role": "editor", "prompt": "hi"}).status_code == 403
    r = client.post("/api/agents/ask", json={"role": "editor", "prompt": "hi"}, headers=H).json()
    assert r["ok"] and r["text"] == "答复" and r["model"] == "gpt-x"
    assert client.post("/api/agents/ask", json={"role": "reviewer", "prompt": "hi"}, headers=H).status_code == 400
    u = client.get("/api/usage?days=1").json()
    assert u["total"]["calls"] == 1 and u["by_purpose"]["ask"]["tokens_out"] == 2


def test_presets_endpoint(client):
    client.post("/api/providers", json={"label": "gw", "base_url": "https://gw.example.com/v1"}, headers=H)
    assert client.put("/api/providers/custom-gw/presets", json={"groups": []}).status_code == 403
    r = client.put("/api/providers/custom-gw/presets", json={"groups": []}, headers=H).json()
    assert next(p for p in r["providers"] if p["id"] == "custom-gw")["presets"] == []
    r = client.put("/api/providers/custom-gw/presets", json={"groups": ["gpt"]}, headers=H).json()
    assert "gpt-5" in next(p for p in r["providers"] if p["id"] == "custom-gw")["models"]


def test_role_prompt_endpoint(client):
    d = client.get("/api/roles/concierge/prompt").json()
    assert "Concierge of eeeyse" in d["prompt"] and "<shared_principles>" in d["prompt"] and d["chars"] > 1000
    assert client.get("/api/roles/nobody/prompt").status_code == 404


def test_profile_endpoints(client):
    assert "画像" in client.get("/profile").text and client.get("/profile").status_code == 200
    assert client.put("/api/profile/base", json={"values": {"role": "x"}}).status_code == 403
    r = client.put("/api/profile/base", json={"values": {"role": "研究员", "level": "中级"}}, headers=H).json()
    assert r["changed"] == 2 and r["base"]["role"] == "研究员"
    assert client.put("/api/profile/base", json={"values": {"level": "大师"}}, headers=H).status_code == 400
    p = client.post("/api/profile/proposals", json={"layer": "base", "changes": [{"field": "level", "value": "资深"}],
                                                    "reason": "持续追问实现细节", "proposed_by": "expert"}, headers=H).json()
    r = client.post(f"/api/profile/proposals/{p['id']}/decide", json={"approve": True}, headers=H).json()
    assert r["base"]["level"] == "资深" and "<user_profile>" in r["rendered"]
    hid = r["history"][0]["id"]
    r = client.post(f"/api/profile/history/{hid}/rollback", headers=H).json()
    assert r["base"]["level"] == "中级"
    assert client.delete("/api/profile", headers=H).json()["base"] == {}


def test_profile_interview_endpoints(client):
    q = client.get("/api/profile/questionnaire?layer=task").json()
    assert len(q["questions"]) == 6 and q["base_ready"] is False
    ans = {"goal": {"choices": ["技术选型"]}, "focus": {"choices": ["MCP / 工具调用"]}}
    assert client.post("/api/profile/interview", json={"layer": "task", "answers": ans}).status_code == 403
    prev = client.post("/api/profile/interview", json={"layer": "task", "answers": ans, "dry_run": True}, headers=H).json()
    assert prev["missing"] == [] and "base" not in prev
    saved = client.post("/api/profile/interview", json={"layer": "task", "answers": ans}, headers=H).json()
    assert saved["task"] == {"goal": "技术选型", "focus": ["MCP / 工具调用"]}
    assert client.post("/api/profile/draft", json={"layer": "base", "text": "x"}, headers=H).status_code in (404, 405)


def test_profile_tags_endpoint_and_assets(client):
    assert client.get("/api/profile/tags").json()["count"] == 0
    client.put("/api/profile/base", json={"values": {"role": "研究员 / 学生", "skills": ["RAG"]}}, headers=H)
    t = client.get("/api/profile/tags?module=github-ai").json()
    assert t["count"] == 2 and t["groups"][0]["label"] == "身份"
    assert client.get("/static/tags.js").status_code == 200
    assert 'src="/static/tags.js"' in client.get("/system").text and 'id="ovtags"' in client.get("/system").text
    assert "/reports" not in client.get("/system").text
