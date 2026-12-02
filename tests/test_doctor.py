"""安装自检 eeeyse doctor：新装（没有 key、没有数据）时只有提示、没有错误；密钥库不可用时报错。"""
import json

import pytest

from conftest import make_root, open_db
from eeeyse import cli
from eeeyse.features.system import doctor


class FakeKeyring:
    def __init__(self, name="Keyring", module="keyring.backends.macOS"):
        self.cls = type(name, (), {"__module__": module})

    def get_keyring(self):
        return self.cls()

    def get_password(self, *_):
        return None


@pytest.fixture
def fresh(tmp_root, monkeypatch):
    root = make_root(tmp_root)
    open_db(root)[1].close()
    monkeypatch.setattr(doctor, "keyring", FakeKeyring())
    return root


def by_name(checks):
    return {c.name: c for c in checks}


def test_fresh_install_has_only_warnings(fresh):
    checks = by_name(doctor.run(online=False))
    assert not [c for c in checks.values() if c.status == doctor.ERROR]
    assert checks["Python"].status == doctor.OK and checks["依赖"].status == doctor.OK
    assert checks["数据库"].status == doctor.OK and "迁移" in checks["数据库"].detail
    assert checks["模型服务商"].status == doctor.WARN and "/settings" in checks["模型服务商"].fix
    assert checks["角色模型"].status == doctor.WARN and "主管" in checks["角色模型"].detail
    assert "可以启动" in doctor.render(list(checks.values()))


def test_missing_keyring_backend_is_error(fresh, monkeypatch):
    monkeypatch.setattr(doctor, "keyring", FakeKeyring("Keyring", "keyring.backends.fail"))
    c = by_name(doctor.run(online=False))["系统密钥库"]
    assert c.status == doctor.ERROR and c.fix


def test_cli_json_exit_code(fresh, capsys):
    assert cli.main(["doctor", "--offline", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert {c["name"] for c in out} >= {"Python", "配置文件", "数据库", "系统密钥库", "模型服务商", "示例任务数据", "端口"}


def test_setup_endpoint_and_banner(fresh, monkeypatch):
    from fastapi.testclient import TestClient

    from eeeyse import server
    from eeeyse.core import config
    monkeypatch.setattr(config, "ROOT", fresh)
    monkeypatch.setenv("EEEYSE_DB", str(fresh / "data" / "eeeyse.db"))
    config.load.cache_clear()
    c = TestClient(server.app, base_url="http://127.0.0.1:8770")
    d = c.get("/api/setup").json()
    assert d["ready"] is False and d["providers_with_key"] == 0 and set(d["missing_core_roles"]) == {"主管", "领域专家"}
    for path in ("/", "/w/github-ai"):
        html = c.get(path).text
        assert 'id="setup-banner"' in html and "/static/setup.js" in html
