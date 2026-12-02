import io
import json
import urllib.error

import pytest

from eeeyse.core import db
from eeeyse.llm import settings
from eeeyse.llm import client as llm
from conftest import make_root, open_db
from test_settings import SECRET, mem_keyring  # noqa: F401


@pytest.fixture
def env(tmp_root, mem_keyring):  # noqa: F811
    root = make_root(tmp_root)
    cfg, con = open_db(root)
    settings.add_custom(con, None, "gw", "https://api.example.com/v1")
    settings.set_key(con, "custom-gw", SECRET)
    settings.update_role(con, "editor", provider_id="custom-gw", model="gpt-x")
    settings.update_role(con, "analyst", provider_id="custom-gw", model="gpt-y",
                         fallback_provider="custom-gw", fallback_model="gpt-z")

    def factory():
        c = db.connect(cfg)
        db.migrate(c, cfg)
        return c
    return cfg, con, factory


def http_error(code, payload):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(json.dumps(payload).encode()))


def test_single_role_ok(env, monkeypatch):
    _, con, _ = env
    seen = []

    def fake_post(url, headers, body, timeout=45):
        seen.append((url, headers.get("Authorization"), body))
        return {"choices": [{"message": {"content": "OK"}}], "usage": {"prompt_tokens": 12, "completion_tokens": 1}}
    monkeypatch.setattr(llm, "post_json", fake_post)
    r = settings.test_role(con, "editor")
    assert r["main"]["ok"] and r["main"]["reply"] == "OK" and r["main"]["tokens_in"] == 12
    assert seen[0][0] == "https://api.example.com/v1/chat/completions"
    assert seen[0][1] == f"Bearer {SECRET}" and seen[0][2]["model"] == "gpt-x"
    assert r["fallback"] is None


def test_max_completion_tokens_retry(env, monkeypatch):
    _, con, _ = env
    bodies = []

    def fake_post(url, headers, body, timeout=45):
        bodies.append(body)
        if "max_tokens" in body:
            raise http_error(400, {"error": {"message": "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens'."}})
        return {"choices": [{"message": {"content": ""}}], "usage": {}}
    monkeypatch.setattr(llm, "post_json", fake_post)
    r = settings.test_role(con, "editor")
    assert r["main"]["ok"] and "已响应" in r["main"]["msg"]
    assert "max_completion_tokens" in bodies[1]


def test_error_is_readable_and_masked(env, monkeypatch):
    _, con, _ = env
    monkeypatch.setattr(llm, "post_json", lambda *a, **k: (_ for _ in ()).throw(
        http_error(404, {"error": {"message": f"model gpt-x not found for key {SECRET}"}})))
    r = settings.test_role(con, "editor")
    assert not r["main"]["ok"] and "404" in r["main"]["msg"] and "not found" in r["main"]["msg"]
    assert SECRET not in r["main"]["msg"]


def test_fallback_is_tested(env, monkeypatch):
    _, con, _ = env
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=45: (
        {"choices": [{"message": {"content": "OK"}}]} if body["model"] == "gpt-z" else (_ for _ in ()).throw(http_error(500, {}))))
    r = settings.test_role(con, "analyst")
    assert not r["main"]["ok"] and r["fallback"]["ok"]


def test_unassigned_and_missing_key(env, mem_keyring):  # noqa: F811
    _, con, _ = env
    assert settings.test_role(con, "reviewer")["main"]["skipped"]
    settings.update_role(con, "operator", provider_id="openai", model="gpt-x")
    assert "已关闭" in settings.test_role(con, "operator")["main"]["msg"]        # 未启用的服务商先报关闭
    settings.update_provider(con, "openai", enabled=True)
    assert "没有设置 Key" in settings.test_role(con, "operator")["main"]["msg"]


def test_test_all_only_assigned_roles(env, monkeypatch):
    _, _, factory = env
    monkeypatch.setattr(llm, "post_json", lambda *a, **k: {"choices": [{"message": {"content": "OK"}}]})
    res = settings.test_all_roles(factory)
    roles = [r["role"] for r in res]
    assert roles == ["analyst", "editor", "embedding"]          # embedding 默认分配了本机 Ollama
    assert all(r["main"]["ok"] for r in res if r["role"] != "embedding")


def test_embedding_uses_embed_endpoint(env, monkeypatch):
    _, con, _ = env
    urls = []

    def fake_post(url, headers, body, timeout=45):
        urls.append(url)
        return {"embeddings": [[0.1] * 1024], "prompt_eval_count": 1}
    monkeypatch.setattr(llm, "post_json", fake_post)
    r = settings.test_role(con, "embedding")
    assert r["main"]["ok"] and "1024" in r["main"]["msg"] and urls[0].endswith("/api/embed")
