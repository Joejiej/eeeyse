"""示例采集从空目录到可导入快照；全程使用 API 桩与内存密钥库，不联网。"""
from datetime import datetime
import json
from unittest.mock import Mock
import urllib.error

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from conftest import make_root, open_db
from test_ingest import repo, snap
from test_settings import mem_keyring  # noqa: F401
from eeeyse.acquire import api, credentials, daily, github
from eeeyse.core import web


@pytest.fixture
def cfg_con(tmp_root, mem_keyring):  # noqa: F811
    return open_db(make_root(tmp_root))


def test_first_run_and_same_day_cache(cfg_con, monkeypatch):
    cfg, con = cfg_con
    credentials.set_token("example-test-token-12345")
    calls = []
    data = snap("2026-12-02", [repo("a/fast", 300)], captured="2026-12-02T09:30:00+08:00")
    monkeypatch.setattr(github, "snapshot", lambda *a: calls.append("snapshot") or data)
    monkeypatch.setattr(github.Client, "readme", lambda *a: calls.append("readme") or "# fast\nA useful model project")
    now = datetime(2026, 12, 2, 12, tzinfo=github.TZ)
    result = daily.run(con, cfg, now=now)
    assert result["status"] == "ok", result
    assert (cfg.snapshots / "2026-12-02.json").exists()
    assert con.execute("SELECT count(*) FROM snapshot").fetchone()[0] == 1
    assert (cfg.summaries_dir / "readmes" / "a__fast.md").is_file()
    assert daily.run(con, cfg, now=now)["status"] == "ok"
    assert calls == ["snapshot", "readme"]
    # 摘录缺失时应补采；失败不写空文件，记录到 manifest，快照不再联网获取。
    (cfg.summaries_dir / "readmes" / "a__fast.md").unlink()
    monkeypatch.setattr(github.Client, "readme", Mock(side_effect=github.FetchError("HTTP 404")))
    result = daily.run(con, cfg, now=now)
    assert result["status"] == "partial" and result["readme_failures"] == 1
    assert calls.count("snapshot") == 1
    manifest = json.loads((cfg.summaries_dir / "readmes" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest[0]["error"] == "HTTP 404" and not manifest[0]["ok"]
    assert not (cfg.summaries_dir / "readmes" / "a__fast.md").exists()


def test_missing_token_failure_and_mutex(cfg_con, monkeypatch):
    cfg, con = cfg_con
    assert daily.run(con, cfg)["status"] == "missing_token"
    credentials.set_token("example-test-token-12345")
    monkeypatch.setattr(github, "snapshot", Mock(side_effect=github.FetchError("GitHub 请求被拒绝或限流")))
    assert daily.run(con, cfg)["status"] == "failed"
    assert not list(cfg.snapshots.glob("*.json"))
    with daily.run_lock(cfg) as locked:
        assert locked
        assert daily.run(con, cfg)["status"] == "running"
    assert "example-test-token-12345" not in json.dumps(daily.status(cfg))


def test_daily_schedule_and_coverage(cfg_con):
    cfg, con = cfg_con
    now = datetime(2026, 12, 2, 8, tzinfo=github.TZ)
    assert daily.due(cfg, startup=True, now=now)
    assert not daily.due(cfg, now=now)
    assert daily.due(cfg, now=now.replace(hour=10))
    board = {"top": [{"full_name": "a/one"}], "categories": {"agent": {"growth": [{"full_name": "a/two"}]}}}
    period = {"boards": {"week": ["a/one", "a/three"]}}
    assert set(daily.selected_repos(board, period)) == {"a/one", "a/two", "a/three"}


def test_token_api_never_returns_secret(cfg_con):
    cfg, con = cfg_con
    app = FastAPI()
    web.install_guard(app)
    app.include_router(api.router)
    client = TestClient(app, base_url="http://127.0.0.1")
    token = "example-test-token-12345"
    assert client.put("/api/acquire/github/token", json={"token": token}).status_code == 403
    response = client.put("/api/acquire/github/token", json={"token": token}, headers={"X-Eeeyse-Token": web.TOKEN})
    assert response.status_code == 200 and token not in response.text
    assert client.get("/api/acquire/github").json()["configured"]
    assert token not in client.get("/api/acquire/github").text
    assert client.delete("/api/acquire/github/token", headers={"X-Eeeyse-Token": web.TOKEN}).status_code == 200
    assert not client.get("/api/acquire/github").json()["configured"]
    assert token not in str(list(con.execute("SELECT payload FROM event")))


def test_authenticated_api_and_rate_limit(monkeypatch):
    client = github.Client("example-test-token-12345")
    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, n):
            return b'{"items":[],"incomplete_results":false}'

    def urlopen(req, **kw):
        requests.append(req)
        return Response()

    monkeypatch.setattr(github.time, "sleep", lambda _: None)
    monkeypatch.setattr(github.urllib.request, "urlopen", urlopen)
    assert client.search("topic:llm") == []
    assert requests[0].headers["Authorization"] == "Bearer example-test-token-12345"
    monkeypatch.setattr(github.urllib.request, "urlopen", Mock(side_effect=urllib.error.HTTPError("x", 429, "bad", {}, None)))
    with pytest.raises(github.FetchError, match="限流"):
        client.search("x")
