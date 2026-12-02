"""团队群聊接口（独立路由，由 server.py 挂载）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from eeeyse.features.chat import service as chat
from eeeyse.core.web import get_con, require_token

router = APIRouter()


@router.get("/api/chat")
def get_chat(w: str = chat.MAIN, limit: int = 60, con=Depends(get_con)):
    try:
        msgs = chat.messages(con, w, limit)
    except chat.ChatError as e:
        raise HTTPException(404, str(e)) from None
    return {"workspace": w, "messages": msgs, "roles": chat.roles(), "default_role": chat.DEFAULT_ROLE,
            "max_mentions": chat.MAX_MENTIONS}


class PostIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    w: str = Field(default=chat.MAIN, max_length=40)


@router.post("/api/chat/messages", dependencies=[Depends(require_token)])
def post_message(body: PostIn, con=Depends(get_con)):
    """保存用户消息，返回需要回答的角色列表；前端再逐个调用 /api/chat/reply，回答依次出现。"""
    try:
        return chat.post_user(con, body.text, body.w)
    except chat.ChatError as e:
        raise HTTPException(400, str(e)) from None


class ReplyIn(BaseModel):
    role: str = Field(max_length=40)
    message_id: int


@router.post("/api/chat/reply", dependencies=[Depends(require_token)])
def post_reply(body: ReplyIn, con=Depends(get_con)):
    try:
        return chat.reply(con, body.role, body.message_id)
    except chat.ChatError as e:
        raise HTTPException(400, str(e)) from None


@router.post("/api/chat/messages/{mid}/room", dependencies=[Depends(require_token)])
def open_room(mid: int, con=Depends(get_con)):
    """按专家的提议开研讨室（用户点击后才创建）。"""
    try:
        return chat.open_room(con, mid)
    except chat.ChatError as e:
        raise HTTPException(404 if "找不到" in str(e) else 400, str(e)) from None


@router.delete("/api/chat", dependencies=[Depends(require_token)])
def delete_chat(w: str = chat.MAIN, con=Depends(get_con)):
    try:
        return {"cleared": chat.clear(con, w)}
    except chat.ChatError as e:
        raise HTTPException(404, str(e)) from None
