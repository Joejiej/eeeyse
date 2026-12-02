"""统一的模型调用助手（L1，ADR-0015）：提示词 + Pydantic 输出模型 → 校验后的结果；失败抛调用方指定的错误。

- 输出格式用 Pydantic 模型定义；`wire_schema` 把模型转成提示词里 <output_contract> 用的 JSON Schema 子集
  （字段顺序、键顺序与原先手写的 schema 一致，提示词不变）。
- 先由 runner 按这个 schema 校验（失败会让模型重试），再用 Pydantic 校验并转成字典。
- 各模块不再自己处理 RunError、ok=False、格式错误。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from eeeyse.core.outputs import Out, wire_schema  # noqa: F401 —— 各模块从这里取基类
from eeeyse.llm import client, runner


class LLMError(RuntimeError):
    """调用失败。need_settings=True 表示角色没有配置可用的模型。"""

    def __init__(self, msg: str, need_settings: bool = False):
        super().__init__(msg)
        self.need_settings = need_settings


@dataclass
class Reply:
    data: dict
    result: Any
    model: str | None = None
    provider_id: str | None = None
    used_fallback: bool = False
    latency_ms: int = 0
    tokens_in: int = 0
    tokens_out: int = 0


# ---------------------------------------------------------------- 调用

def ask(con: sqlite3.Connection, role: str, prompt: str, *, output: type[BaseModel], system: str = "", purpose: str = "task",
        module: str | None = None, max_tokens: int = 1024, timeout: float = client.TIMEOUT, run=None,
        error: type[Exception] = LLMError, fail: str = "调用失败") -> Reply:
    """调用 role 当前配置的模型，返回按 output 校验后的结果。失败抛 error（消息以 fail 开头）。"""
    try:
        res = (run or runner.run)(con, role, prompt, system=system, schema=wire_schema(output), use_envelope=False,
                                  max_tokens=max_tokens, module=module, purpose=purpose, timeout=timeout)
    except runner.RunError as e:
        raise _err(error, str(e), True) from None
    if not res.ok:
        raise _err(error, (f"{fail}：" if fail else "") + (res.errors[-1] if res.errors else "调用失败")[:300])
    try:
        obj = output.model_validate(res.data or {})
    except ValidationError as e:
        first = e.errors()[0]
        raise _err(error, (f"{fail}：" if fail else "") + f"输出格式不符（{'.'.join(map(str, first['loc']))}：{first['msg']}）") from None
    return Reply(data=obj.model_dump(exclude_unset=True), result=obj, model=res.model, provider_id=getattr(res, "provider_id", None),
                 used_fallback=getattr(res, "used_fallback", False), latency_ms=getattr(res, "latency_ms", 0),
                 tokens_in=getattr(res, "tokens_in", 0), tokens_out=getattr(res, "tokens_out", 0))


def _err(cls: type[Exception], msg: str, need_settings: bool = False) -> Exception:
    e = cls(msg)
    if isinstance(e, LLMError):
        e.need_settings = need_settings
    else:
        e.need_settings = need_settings  # type: ignore[attr-defined]
    return e
