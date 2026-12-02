"""请求上下文（L0，ADR-0005）：一次请求或一次后台作业是「谁」在操作。

本机版固定为本机用户；转服务器多人版时由身份端口填入真实用户，业务函数不用改签名。
"""
from __future__ import annotations

from dataclasses import dataclass

LOCAL_USER = "local"


@dataclass(frozen=True)
class Context:
    user_id: str = LOCAL_USER

    @property
    def is_local(self) -> bool:
        return self.user_id == LOCAL_USER


LOCAL = Context()


def get_context() -> Context:
    """FastAPI 依赖：取当前请求的上下文。本机版恒为本机用户。"""
    return LOCAL
