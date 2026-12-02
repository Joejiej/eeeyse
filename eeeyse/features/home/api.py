"""生成式首页接口（独立路由，由 server.py 挂载）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from eeeyse.features.home import service as home
from eeeyse.core.web import get_con, require_token
from eeeyse.features import workspace

router = APIRouter()


def _check(con, w: str) -> None:
    if not workspace.exists(con, w):
        raise HTTPException(404, f"没有工作任务 {w}")


@router.get("/api/home")
def get_home(w: str = home.MODULE, con=Depends(get_con)):
    _check(con, w)
    return home.state(con, w)


@router.post("/api/home/generate", dependencies=[Depends(require_token)])
def generate(w: str = home.MODULE, con=Depends(get_con)):
    """让该任务的主管按当天数据与画像重新编排任务主页（约 30–90 秒）。"""
    _check(con, w)
    try:
        return {"ok": True, "current": home.generate(con, w)}
    except home.HomeError as e:
        status = 409 if "正在生成" in str(e) else 400
        raise HTTPException(status, str(e)) from None
