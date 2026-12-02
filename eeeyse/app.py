"""应用组装（组装层，只有这里和启动入口可以同时看到所有模块）。

- `wire()`：登记模块之间的联动——领域事件的订阅、模型上下文提供者、视图扩展、每分钟巡检、热点默认来源目录。
  业务模块之间因此不必互相导入（《总体规划》§3.3.3、§3.5）。导入本模块即完成登记。
- `create_app()`：组装 FastAPI 应用——本机访问保护、错误处理、静态文件、各功能的接口路由、后台调度。
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from eeeyse.acquire.catalog import default_hot_sources
from eeeyse.core import config, db, events, jobs
from eeeyse.core.context import get_context
from eeeyse.core.web import WEB, install_guard
from eeeyse.features.autopilot.api import router as autopilot_router
from eeeyse.features.chat.api import router as chat_router
from eeeyse.features.daily.api import router as daily_router
from eeeyse.features.home.api import router as home_router
from eeeyse.features.hot.api import router as hot_router
from eeeyse.features.profile.api import router as profile_router
from eeeyse.features.rooms.api import router as rooms_router
from eeeyse.features.system.api import router as system_router
from eeeyse.features.system.api_agents import router as agents_router
from eeeyse.features.workspace.api import router as workspace_router
from eeeyse.data.sources.github import freshness
from eeeyse.features import autopilot, hot, profile, workspace
from eeeyse.llm import runner, settings

ROUTERS = [system_router, agents_router, profile_router, chat_router, home_router, workspace_router,
           daily_router, autopilot_router, rooms_router, hot_router]


def _task_context(con, role: str, module: str | None) -> str:
    """<work_task>（主责专家再加 <expert_persona>），放在调用方 system 之前。"""
    task = workspace.context_block(con, module)
    if role == "expert":
        task = "\n\n".join(x for x in (task, workspace.expert_persona(con, module)) if x)
    return task


def _profile_context(con, role: str, module: str | None) -> str:
    """<user_profile>，放在调用方 system 之后。"""
    return profile.render(con, module) if role in profile.PROFILE_ROLES else ""


def wire() -> None:
    """登记模块之间的联动（幂等）。"""
    events.subscribe(events.WORKSPACE_CONFIRMED, autopilot.on_workspace_confirmed)
    events.subscribe(events.BATCH_ACCEPTED, autopilot.on_batch_accepted)
    events.subscribe(events.SIGNALS_ACCEPTED, hot.on_signals_accepted)
    runner.register_context("task", _task_context)
    runner.register_context("profile", _profile_context)
    workspace.register_view_extension("build", autopilot.summary)
    hot.set_default_sources(default_hot_sources)            # 来源目录由信息采集模块维护（ADR-0010）
    jobs.register_ticker("autopilot", autopilot.tick)       # 条目文件交付、推进未完成的构建、到点的每日运行
    jobs.register_ticker("hot", hot.tick)                    # 信号文件交付、每天一期简报


wire()


def startup_check() -> dict:
    """启动时检查数据是否已更新到今天：补导入已生成的快照；没有今天的快照时只提示，不采集。"""
    con = db.new_con()
    try:
        res = freshness.check(con, config.load())
    finally:
        con.close()
    mark = {"ok": "✓", "waiting": "…", "behind": "!", "no_source": "-", "error": "!"}.get(res["status"], "·")
    print(f"[数据检查] {mark} {res['message']}")
    return res


@asynccontextmanager
async def lifespan(_: FastAPI):
    startup_check()                      # 每次启动先检查数据是否已更新到今天
    jobs.start_scheduler()               # 每分钟巡检一次（EEEYSE_AUTOPILOT=off 时不启动）
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="eeeyse", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    install_guard(app)

    @app.exception_handler(settings.SettingsError)
    async def settings_error(_: Request, exc: settings.SettingsError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")
    for r in ROUTERS:                   # 每个接口都先取请求上下文（本机版恒为本机用户，ADR-0005）
        app.include_router(r, dependencies=[Depends(get_context)])
    return app
