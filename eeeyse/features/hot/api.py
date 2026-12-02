"""领域热点接口（独立路由，由 server.py 挂载）。页面写操作需要会话令牌；交付接口用需求单令牌。"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from eeeyse.features.hot import service as hot
from eeeyse.features import workspace
from eeeyse.core.web import get_con, require_token

router = APIRouter()


def _ws(con, wid: str) -> None:
    if not workspace.exists(con, wid):
        raise HTTPException(404, f"没有工作任务 {wid}")


def _err(e: Exception):
    msg = str(e)
    raise HTTPException(404 if msg.startswith("没有") else 409 if "正在" in msg else 400, msg) from None


@router.get("/api/w/{wid}/hot")
def get_hot(wid: str, day: str | None = None, con=Depends(get_con)):
    _ws(con, wid)
    return hot.state(con, wid, day)


@router.post("/api/w/{wid}/hot/generate", dependencies=[Depends(require_token)])
def generate(wid: str, con=Depends(get_con)):
    """后台生成今天的热点简报（约 1–4 分钟）；页面轮询 GET /api/w/{wid}/hot 的 generating。"""
    _ws(con, wid)
    hot.ensure(con, wid)
    if hot.generating(wid):
        raise HTTPException(409, "热点正在生成，请稍候")
    started = hot.kick(wid)
    return {"started": started}


@router.post("/api/w/{wid}/hot/request", dependencies=[Depends(require_token)])
def issue_request(wid: str, con=Depends(get_con)):
    _ws(con, wid)
    try:
        return hot.issue(con, wid)
    except hot.HotError as e:
        _err(e)


class SourceIn(BaseModel):
    enabled: bool


@router.post("/api/w/{wid}/hot/sources/{sid}", dependencies=[Depends(require_token)])
def set_source(wid: str, sid: str, body: SourceIn, con=Depends(get_con)):
    _ws(con, wid)
    try:
        return {"sources": hot.set_source(con, wid, sid, body.enabled)}
    except hot.HotError as e:
        _err(e)


class NewSourceIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    tier: int
    kind: str = Field(max_length=20)
    home: str = Field(default="", max_length=300)


@router.post("/api/w/{wid}/hot/sources", dependencies=[Depends(require_token)])
def add_source(wid: str, body: NewSourceIn, con=Depends(get_con)):
    _ws(con, wid)
    try:
        return {"sources": hot.add_source(con, wid, body.name, body.tier, body.kind, body.home)}
    except hot.HotError as e:
        _err(e)


class TipIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    source: str = Field(default="", max_length=80)
    text: str = Field(default="", max_length=4000)
    url: str = Field(default="", max_length=1000)


@router.post("/api/w/{wid}/hot/signals", dependencies=[Depends(require_token)])
def add_tip(wid: str, body: TipIn, con=Depends(get_con)):
    """用户提交线索：只用用户写的内容，不打开链接。"""
    _ws(con, wid)
    try:
        return {"signal": hot.add_user_signal(con, wid, body.title, body.source, body.text, body.url)}
    except hot.HotError as e:
        _err(e)


@router.get("/api/w/{wid}/hot/signals")
def list_signals(wid: str, day: str, con=Depends(get_con)):
    _ws(con, wid)
    return {"signals": hot.signals_of_day(con, wid, day)}


@router.post("/api/w/{wid}/hot/topics/{tid}/room", dependencies=[Depends(require_token)])
def topic_room(wid: str, tid: int, day: str | None = None, con=Depends(get_con)):
    _ws(con, wid)
    try:
        return hot.open_room(con, wid, tid, day)
    except hot.HotError as e:
        _err(e)


@router.post("/api/hot/inbox/{rid}")
def inbox(rid: str, batch: dict = Body(...), con=Depends(get_con),
          x_eeeyse_request_token: str | None = Header(default=None)):
    """推送交付一个信号批次（eeeyse.signals/1）。入库后后台生成当天简报。"""
    try:
        req = hot.check_token(con, rid, x_eeeyse_request_token)
    except PermissionError as e:
        raise HTTPException(403, str(e)) from None
    except hot.HotError as e:
        raise HTTPException(404 if "没有" in str(e) else 409, str(e)) from None
    return hot.receive(con, req, batch, "push")          # 入库后发「信号已入库」事件，领域热点订阅后生成简报
