"""研讨室接口与页面（独立路由，由 server.py 挂载）。写操作需要会话令牌。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from eeeyse.features.rooms import service as rooms
from eeeyse.features.rooms import sandbox
from eeeyse.features import workspace
from eeeyse.core.web import page, get_con, require_token

router = APIRouter()


def _err(e: Exception):
    msg = str(e)
    raise HTTPException(404 if msg.startswith("没有") else 409 if "正在" in msg else 400, msg) from None


@router.get("/w/{wid}/r/{rid}", response_class=HTMLResponse)
def room_page(wid: str, rid: str):
    return page("room.html")


@router.get("/api/w/{wid}/rooms")
def list_rooms(wid: str, con=Depends(get_con)):
    if not workspace.exists(con, wid):
        raise HTTPException(404, f"没有工作任务 {wid}")
    return {"rooms": rooms.list_rooms(con, wid), "sandbox": sandbox.available()}


class CreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=60)
    question: str = Field(default="", max_length=600)
    success: str = Field(default="", max_length=400)
    pin: str | None = Field(default=None, max_length=300)


@router.post("/api/w/{wid}/rooms", dependencies=[Depends(require_token)])
def create(wid: str, body: CreateIn, con=Depends(get_con)):
    try:
        return rooms.create(con, wid, body.title, body.question, body.success, body.pin)
    except rooms.RoomError as e:
        _err(e)


@router.get("/api/rooms/{rid}")
def get_room(rid: str, con=Depends(get_con)):
    try:
        return rooms.get(con, rid)
    except rooms.RoomError as e:
        _err(e)


class ArchiveIn(BaseModel):
    archived: bool


@router.post("/api/rooms/{rid}/archive", dependencies=[Depends(require_token)])
def archive(rid: str, body: ArchiveIn, con=Depends(get_con)):
    try:
        return rooms.archive(con, rid, body.archived)
    except rooms.RoomError as e:
        _err(e)


@router.get("/api/rooms/{rid}/search")
def search(rid: str, q: str = "", con=Depends(get_con)):
    try:
        return {"items": rooms.search(con, rid, q)}
    except Exception as e:  # noqa: BLE001
        _err(e)


class MaterialIn(BaseModel):
    kind: str = Field(max_length=10)
    ref: str | None = Field(default=None, max_length=300)
    title: str = Field(default="", max_length=120)
    content: str = Field(default="", max_length=1_100_000)


@router.post("/api/rooms/{rid}/materials", dependencies=[Depends(require_token)])
def add_material(rid: str, body: MaterialIn, con=Depends(get_con)):
    try:
        if body.kind == "item":
            return rooms.pin_item(con, rid, body.ref or "")
        return rooms.add_text(con, rid, body.kind, body.title, body.content)
    except rooms.RoomError as e:
        _err(e)


@router.delete("/api/rooms/{rid}/materials/{mid}", dependencies=[Depends(require_token)])
def remove_material(rid: str, mid: int, con=Depends(get_con)):
    try:
        return rooms.remove_material(con, rid, mid)
    except rooms.RoomError as e:
        _err(e)


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/api/rooms/{rid}/messages", dependencies=[Depends(require_token)])
def post_message(rid: str, body: MessageIn, con=Depends(get_con)):
    """保存用户消息；随后调用 /reply 让主责专家回答（约 30–90 秒）。"""
    try:
        return {"message": rooms.post_user(con, rid, body.text)}
    except rooms.RoomError as e:
        _err(e)


@router.post("/api/rooms/{rid}/reply", dependencies=[Depends(require_token)])
def reply(rid: str, con=Depends(get_con)):
    try:
        return rooms.expert_reply(con, rid)
    except rooms.RoomError as e:
        _err(e)


class DecideIn(BaseModel):
    approve: bool
    feedback: str = Field(default="", max_length=1000)


@router.post("/api/rooms/{rid}/experiments/{eid}/decide", dependencies=[Depends(require_token)])
def decide(rid: str, eid: int, body: DecideIn, con=Depends(get_con)):
    """批准即运行（A 档只读分析 / B 档沙箱脚本），再由专家解读；拒绝可附修改意见。"""
    try:
        return rooms.decide(con, rid, eid, body.approve, body.feedback)
    except (rooms.RoomError, sandbox.SandboxError) as e:
        _err(e)


@router.get("/api/rooms/{rid}/experiments/{eid}/files/{name}")
def output_file(rid: str, eid: int, name: str):
    try:
        p = sandbox.output_file(rid, eid, name)
    except sandbox.SandboxError as e:
        raise HTTPException(404, str(e)) from None
    return FileResponse(p, media_type="text/plain; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{p.name}"'})


@router.post("/api/rooms/{rid}/reports", dependencies=[Depends(require_token)])
def write_report(rid: str, con=Depends(get_con)):
    try:
        return rooms.write_report(con, rid)
    except rooms.RoomError as e:
        _err(e)


@router.post("/api/rooms/{rid}/reports/{rep}/finalize", dependencies=[Depends(require_token)])
def finalize(rid: str, rep: int, con=Depends(get_con)):
    try:
        return rooms.finalize(con, rid, rep)
    except rooms.RoomError as e:
        _err(e)


@router.get("/api/rooms/{rid}/reports/{rep}.md", response_class=PlainTextResponse)
def report_md(rid: str, rep: int, con=Depends(get_con)):
    try:
        return PlainTextResponse(rooms.report_markdown(con, rid, rep), media_type="text/markdown; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="report-{rid}-v{rep}.md"'})
    except rooms.RoomError as e:
        _err(e)


class AdoptIn(BaseModel):
    kind: str = Field(max_length=20)
    text: str = Field(default="", max_length=2000)
    ref: str = Field(default="", max_length=300)
    source: dict | None = None


@router.post("/api/rooms/{rid}/adopt", dependencies=[Depends(require_token)])
def adopt(rid: str, body: AdoptIn, con=Depends(get_con)):
    try:
        return rooms.adopt(con, rid, body.kind, body.text, body.ref, body.source)
    except rooms.RoomError as e:
        _err(e)
