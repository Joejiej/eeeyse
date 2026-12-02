"""领域事件（L0，《总体规划》§3.3.3）：上下文之间的联动不再直接调用，而是发出事件、由订阅方处理。

- 发出方在事务提交之后调用 `publish`；订阅方失败只记日志，不影响发出方。
- v0.18 为进程内同步分发；v0.20 起订阅方改由作业端口执行。
- 订阅关系由组装层（`eeeyse/app.py`）登记，业务模块之间不互相导入。
- 审计日志（event 表）仍用 `db.event` 记录，和领域事件是两回事。
"""
from __future__ import annotations

import sqlite3
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field

# 初始事件（《总体规划》表 6）
BATCH_ACCEPTED = "batch.accepted"            # 数据接入 → 自动构建
SIGNALS_ACCEPTED = "signals.accepted"        # 数据接入 → 领域热点
WORKSPACE_CONFIRMED = "workspace.confirmed"  # 工作任务 → 自动构建


@dataclass(frozen=True)
class Event:
    name: str
    workspace_id: str | None
    data: dict = field(default_factory=dict)
    con: sqlite3.Connection | None = field(default=None, compare=False, repr=False)   # 同步分发时借用发出方的连接（已提交）


Handler = Callable[[Event], None]
_subs: dict[str, list[Handler]] = {}


def subscribe(name: str, handler: Handler) -> None:
    lst = _subs.setdefault(name, [])
    if handler not in lst:
        lst.append(handler)


def subscribers(name: str) -> list[Handler]:
    return list(_subs.get(name, []))


def publish(name: str, workspace_id: str | None = None, *, con: sqlite3.Connection | None = None, **data) -> int:
    """分发事件，返回成功处理的订阅方个数。"""
    ev = Event(name, workspace_id, data, con)
    ok = 0
    for h in subscribers(name):
        try:
            h(ev)
            ok += 1
        except Exception:  # noqa: BLE001 —— 订阅方失败不影响发出方
            print(f"[events] {name} 的订阅方 {getattr(h, '__qualname__', h)} 出错：\n{traceback.format_exc(limit=3)}")
    return ok
