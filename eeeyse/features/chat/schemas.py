"""群聊：模型输出格式（回答组件；领域专家的回答可附研讨室提议）。"""
from __future__ import annotations

from eeeyse.core.genui import Blocks
from eeeyse.core.outputs import Out


class RoomProposal(Out):
    title: str
    question: str
    pins: list[str] | None = None


class ExpertReply(Blocks):
    room: RoomProposal | None = None
