import json

import keyring
import pytest
from keyring.backend import KeyringBackend

from eeeyse.llm import settings
from conftest import make_root, open_db


class MemKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.d = {}

    def get_password(self, s, u):
        return self.d.get((s, u))

    def set_password(self, s, u, p):
        self.d[(s, u)] = p

    def delete_password(self, s, u):
        if (s, u) not in self.d:
            raise keyring.errors.PasswordDeleteError()
        del self.d[(s, u)]


@pytest.fixture
def mem_keyring():
    old = keyring.get_keyring()
    kr = MemKeyring()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(old)


@pytest.fixture
def con(tmp_root, mem_keyring):
    _, c = open_db(make_root(tmp_root))
    return c


SECRET = "sk-test-1234567890abcd"


def test_defaults_and_no_plaintext(con, mem_keyring):
    snap = settings.snapshot(con)
    assert {p["id"] for p in snap["providers"]} >= {"anthropic", "openai", "ollama"}
    emb = next(r for r in snap["roles"] if r["role"] == "embedding")
    assert emb["provider_id"] == "ollama" and emb["model"] == "qwen3-embedding:0.6b"
    hint = settings.set_key(con, "anthropic", SECRET)
    assert hint == "…abcd"
    assert mem_keyring.d[("eeeyse", "provider:anthropic")] == SECRET
    dump = json.dumps(settings.snapshot(con)) + json.dumps([dict(r) for r in con.execute("SELECT * FROM provider")]) \
        + json.dumps([dict(r) for r in con.execute("SELECT * FROM event")])
    assert SECRET not in dump


def test_key_validation_and_delete(con, mem_keyring):
    with pytest.raises(settings.SettingsError):
        settings.set_key(con, "openai", "short")
    with pytest.raises(settings.SettingsError):
        settings.set_key(con, "openai", "has space inside key")
    settings.set_key(con, "openai", SECRET)
    settings.delete_key(con, "openai")
    assert ("eeeyse", "provider:openai") not in mem_keyring.d
    assert not next(p for p in settings.snapshot(con)["providers"] if p["id"] == "openai")["key_set"]


def test_custom_provider_auto_id(con):
    assert settings.add_custom(con, None, "My Gateway", "https://gw.example.com/v1") == "custom-my-gateway"
    assert settings.add_custom(con, None, "My Gateway", "https://gw2.example.com/v1") == "custom-my-gateway-2"
    assert settings.add_custom(con, None, "我的网关", "https://gw3.example.com/v1") == "custom-gw"
    assert settings.add_custom(con, "mygw", "x", "https://gw4.example.com/v1") == "custom-mygw"   # 自动补前缀
    with pytest.raises(settings.SettingsError):
        settings.add_custom(con, None, "  ", "https://gw.example.com/v1")
    with pytest.raises(settings.SettingsError):
        settings.add_custom(con, None, "x", "")


def test_custom_provider_rules(con):
    with pytest.raises(settings.SettingsError):
        settings.add_custom(con, "custom-gw", "x", "http://gw.example.com/v1")      # 非本机必须 https
    settings.add_custom(con, "custom-gw", "我的网关", "https://gw.example.com/v1/")
    p = next(p for p in settings.snapshot(con)["providers"] if p["id"] == "custom-gw")
    assert p["base_url"] == "https://gw.example.com/v1" and p["custom"]
    settings.update_role(con, "editor", provider_id="custom-gw", model="m1")
    settings.remove_custom(con, "custom-gw")
    ed = next(r for r in settings.snapshot(con)["roles"] if r["role"] == "editor")
    assert ed["provider_id"] is None and ed["model"] is None
    with pytest.raises(settings.SettingsError):
        settings.remove_custom(con, "openai")


def test_role_rules(con):
    settings.update_role(con, "expert", provider_id="anthropic", model="  some-model  ", daily_budget_usd=3)
    r = next(r for r in settings.snapshot(con)["roles"] if r["role"] == "expert")
    assert r["model"] == "some-model" and r["runtime"] == "hermes" and r["daily_budget_usd"] == 3
    with pytest.raises(settings.SettingsError):
        settings.update_role(con, "embedding", provider_id="openai", model="x")
    with pytest.raises(settings.SettingsError):
        settings.update_role(con, "nobody", provider_id=None, model=None)
    with pytest.raises(settings.SettingsError):
        settings.update_role(con, "editor", provider_id="anthropic", model="x", daily_budget_usd=-1)


def test_connection_test_masks_key(con, monkeypatch):
    settings.set_key(con, "openai", SECRET)
    settings.set_presets(con, "openai", [])          # 只看接口拉回的列表
    monkeypatch.setattr(settings, "_list_models", lambda kind, base, key: ["m-b", "m-a", "m-a"])
    res = settings.test_provider(con, "openai")
    assert res["ok"] and res["models"] == ["m-a", "m-b"]

    def boom(kind, base, key):
        raise RuntimeError(f"bad key {key}")
    monkeypatch.setattr(settings, "_list_models", boom)
    res = settings.test_provider(con, "openai")
    assert not res["ok"] and SECRET not in res["msg"]
    p = next(p for p in settings.snapshot(con)["providers"] if p["id"] == "openai")
    assert p["models"] == ["m-a", "m-b"]                     # 失败时保留上次的模型列表
    with pytest.raises(settings.SettingsError):
        settings.test_provider(con, "anthropic")             # 没有 Key


def test_missing_v1_is_detected_and_fixed(con, monkeypatch):
    settings.add_custom(con, None, "gw", "https://api.example.com")
    settings.set_key(con, "custom-gw", SECRET)
    calls = []

    def fake(kind, base, key):
        calls.append(base)
        if not base.endswith("/v1"):
            raise settings.NotJSON(base + "/models", "text/html")   # 站点首页
        return ["m1"]
    monkeypatch.setattr(settings, "_list_models", fake)
    res = settings.test_provider(con, "custom-gw")
    assert res["ok"] and res["fixed_base"] == "https://api.example.com/v1"
    assert calls == ["https://api.example.com", "https://api.example.com/v1"]
    p = next(p for p in settings.snapshot(con)["providers"] if p["id"] == "custom-gw")
    assert p["base_url"] == "https://api.example.com/v1" and "已自动修正" in p["test"]["msg"]


def test_non_json_without_fix_gives_readable_error(con, monkeypatch):
    settings.add_custom(con, None, "gw", "https://api.example.com/v1")
    settings.set_key(con, "custom-gw", SECRET)
    monkeypatch.setattr(settings, "_list_models",
                        lambda kind, base, key: (_ for _ in ()).throw(settings.NotJSON(base, "text/html")))
    res = settings.test_provider(con, "custom-gw")
    assert not res["ok"] and "网页（HTML）" in res["msg"] and "JSONDecodeError" not in res["msg"]


def test_model_list_formats():
    f = settings._model_ids
    assert f({"data": [{"id": "gpt-a"}, {"id": "gpt-b"}]}) == ["gpt-a", "gpt-b"]
    assert f({"data": ["gpt-a", "gpt-b"]}) == ["gpt-a", "gpt-b"]
    assert f({"models": [{"name": "models/gemini-x"}]}) == ["gemini-x"]
    assert f(["m1", {"model": "m2"}]) == ["m1", "m2"]
    assert f({"data": {"models": [{"model_name": "m3"}]}}) == ["m3"]
    assert f({"object": "list", "data": []}) == []


def test_manual_models(con, monkeypatch):
    settings.add_custom(con, None, "gw", "https://api.example.com/v1")
    settings.set_key(con, "custom-gw", SECRET)
    settings.set_presets(con, "custom-gw", [])        # 只看手动模型
    monkeypatch.setattr(settings, "_list_models", lambda kind, base, key: [])
    res = settings.test_provider(con, "custom-gw")
    assert res["ok"] and "手动添加" in res["msg"]
    assert settings.set_manual_models(con, "custom-gw", ["gpt-5", " gpt-5-mini ", "gpt-5", ""]) == ["gpt-5", "gpt-5-mini"]
    p = next(p for p in settings.snapshot(con)["providers"] if p["id"] == "custom-gw")
    assert p["models"] == ["gpt-5", "gpt-5-mini"] and p["manual_models"] == ["gpt-5", "gpt-5-mini"]
    with pytest.raises(settings.SettingsError):
        settings.set_manual_models(con, "custom-gw", ["has space"])
    settings.set_manual_models(con, "custom-gw", [])
    assert next(p for p in settings.snapshot(con)["providers"] if p["id"] == "custom-gw")["models"] == []


def test_gpt_presets(con):
    snap = settings.snapshot(con)
    openai = next(p for p in snap["providers"] if p["id"] == "openai")
    assert openai["presets"] == ["gpt"] and openai["models"] == ["gpt-4.1", "gpt-5", "gpt-5-mini"]
    assert next(p for p in snap["providers"] if p["id"] == "deepseek")["preset_models"] == []
    settings.add_custom(con, None, "gw", "https://api.example.com/v1")             # 新建的自定义服务商默认带 gpt 预设
    settings.set_manual_models(con, "custom-gw", ["my-model"])
    gw = next(p for p in settings.snapshot(con)["providers"] if p["id"] == "custom-gw")
    assert gw["models"] == ["gpt-4.1", "gpt-5", "gpt-5-mini", "my-model"]
    settings.set_presets(con, "custom-gw", [])                                       # 关闭后只剩手动模型
    gw = next(p for p in settings.snapshot(con)["providers"] if p["id"] == "custom-gw")
    assert gw["models"] == ["my-model"] and gw["presets"] == []
    with pytest.raises(settings.SettingsError):
        settings.set_presets(con, "custom-gw", ["nope"])
