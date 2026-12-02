"""eeeyse 本地服务入口。

应用由 `eeeyse.app.create_app()` 组装；本文件只保留启动入口；采集路由与后台作业由可选插件挂载（ADR-0010）。
安全约定见 `eeeyse/core/web.py`。
"""
from __future__ import annotations

import os

import uvicorn

from eeeyse.acquire.startup import install as install_acquire_startup
from eeeyse.app import create_app
from eeeyse.core.web import TOKEN, WEB  # noqa: F401 —— 测试与旧调用方按 server.TOKEN 等名字使用

app = create_app()
install_acquire_startup(app)


def run(port: int = 8770) -> None:
    os.environ.setdefault("EEEYSE_PORT", str(port))
    print(f"eeeyse 工作台 -> http://127.0.0.1:{port}/  （Ctrl+C 停止）")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
