"""可选采集插件：非阻塞启动、后台互斥与关闭模式。"""
from contextlib import asynccontextmanager
import threading

from fastapi import FastAPI
from fastapi.testclient import TestClient

from eeeyse.acquire import startup
from eeeyse.core import jobs


def test_optional_plugin_and_idempotent_install(monkeypatch):
    order = []

    @asynccontextmanager
    async def original(app):
        order.append("app")
        yield

    app = FastAPI(lifespan=original)
    monkeypatch.setattr(startup, "trigger", lambda **kw: order.append("submit") or True)
    with TestClient(app):
        pass
    assert order == ["app"]
    order.clear()
    startup.install(app)
    startup.install(app)
    with TestClient(app):
        assert app.state.acquire_startup_installed
    assert order == ["app", "submit"]


def test_background_submit_is_nonblocking_and_serial(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    threads = []
    monkeypatch.setenv("EEEYSE_AUTOPILOT", "thread")
    monkeypatch.setattr(startup.daily, "due", lambda *a, **k: True)

    def collect(con, cfg, **kw):
        entered.set()
        release.wait(5)
        return {"message": "done"}

    def submit(name, work):
        thread = threading.Thread(target=work, args=(None,))
        thread.start()
        threads.append(thread)
        return True

    monkeypatch.setattr(startup.daily, "run", collect)
    monkeypatch.setattr(jobs, "submit", submit)
    try:
        assert startup.trigger(startup=True)
        assert entered.wait(1)
        assert not startup.trigger(startup=True)
    finally:
        release.set()
        for thread in threads:
            thread.join(5)
    monkeypatch.setenv("EEEYSE_AUTOPILOT", "off")
    assert not startup.trigger(startup=True)
