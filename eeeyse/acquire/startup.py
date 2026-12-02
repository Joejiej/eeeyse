"""可选采集插件：后台启动补采、每日巡检与采集路由；不调用外部仓库。"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from eeeyse.core import config, jobs
from . import daily
from . import api


def trigger(con=None, *, startup: bool = False, force: bool = False) -> bool:
    if jobs.mode() == "off":
        return False
    cfg = config.load()
    if not force and not daily.due(cfg, startup=startup):
        return False
    guard = jobs.lock(f"acquire:github:{cfg.root}")
    if not guard.acquire(blocking=False):
        return False

    def work(connection):
        try:
            result = daily.run(connection, cfg, force=force)
            print(f"[采集检查] {result['message']}", flush=True)
        finally:
            guard.release()

    try:
        submitted = jobs.submit("acquire-github", work)
    except Exception:
        guard.release()
        raise
    if not submitted:
        guard.release()
    return submitted


def install(app: FastAPI) -> None:
    """显式安装路由与后台生命周期；create_app() 可完全不加载采集。"""
    if getattr(app.state, "acquire_startup_installed", False):
        return
    previous = app.router.lifespan_context
    app.include_router(api.router)
    api.register_trigger(trigger)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        jobs.register_ticker("acquire-github", trigger)
        async with previous(application) as state:
            trigger(startup=True)
            yield state

    app.router.lifespan_context = lifespan
    app.state.acquire_startup_installed = True
