"""Web 公共依赖（L0）：会话令牌、数据库连接、页面返回、本机访问保护。

安全约定
- 只监听 127.0.0.1；
- 校验 Host 头，只接受 127.0.0.1 / localhost（防 DNS 重绑定）；
- 所有写操作必须带 X-Eeeyse-Token（每次启动随机生成，只嵌在本服务返回的页面里），其他网站无法伪造请求；
- 不开 CORS；任何响应都不含明文 API Key。
"""
from __future__ import annotations

import secrets
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from eeeyse.core import config, db

WEB = Path(__file__).resolve().parents[1] / "web"
TOKEN = secrets.token_urlsafe(24)
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")


def get_con():
    cfg = config.load()
    con = db.connect(cfg)
    db.migrate(con, cfg)
    try:
        yield con
    finally:
        con.close()


def require_token(request: Request) -> None:
    if not secrets.compare_digest(request.headers.get("x-eeeyse-token", ""), TOKEN):
        raise HTTPException(403, "缺少或错误的会话令牌，请刷新设置页")


def page(name: str) -> HTMLResponse:
    html = (WEB / name).read_text(encoding="utf-8").replace("__EEEYSE_TOKEN__", TOKEN)
    return HTMLResponse(html, headers={"Content-Security-Policy": CSP})


def install_guard(app: FastAPI) -> None:
    @app.middleware("http")
    async def host_guard(request: Request, call_next):
        host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
        if host not in ALLOWED_HOSTS:
            return JSONResponse({"detail": "只接受本机访问"}, status_code=403)
        resp = await call_next(request)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp
