"""后台执行（L0）：后台作业与每分钟巡检的临时实现。

接口按 v0.20 的作业端口设计（ADR-0008）：业务模块只调用 `submit`、`lock`、`busy`、`register_ticker`；
v0.20 把实现换成 Huey，业务模块不用改。
EEEYSE_AUTOPILOT=off 时不运行后台作业（测试用）；=sync 时在调用者线程里运行；默认 thread。
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections.abc import Callable

from eeeyse.core import db

TICK_SECONDS = 60
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()
_tickers: list[tuple[str, Callable[[sqlite3.Connection], object]]] = []
_sched: threading.Thread | None = None


def mode() -> str:
    return os.environ.get("EEEYSE_AUTOPILOT", "thread")


def lock(key: str) -> threading.Lock:
    """同一个 key 同一时间只跑一个（如「autopilot:<任务>」「hot:<任务>」）。"""
    with _guard:
        return _locks.setdefault(key, threading.Lock())


def busy(key: str) -> bool:
    return lock(key).locked()


def submit(name: str, fn: Callable[[sqlite3.Connection], object]) -> bool:
    """在后台执行 fn(新连接)。返回是否已提交（off 模式下不执行）。"""
    m = mode()
    if m == "off":
        return False

    def work():
        con = db.new_con()
        try:
            fn(con)
        except Exception as e:  # noqa: BLE001
            print(f"[jobs] {name} 失败：{type(e).__name__}: {e}")
        finally:
            con.close()

    if m == "sync":
        work()
    else:
        threading.Thread(target=work, name=name, daemon=True).start()
    return True


def register_ticker(name: str, fn: Callable[[sqlite3.Connection], object]) -> None:
    """登记每分钟巡检一次的函数（由组装层登记）。"""
    if all(n != name for n, _ in _tickers):
        _tickers.append((name, fn))


def tick(con: sqlite3.Connection) -> dict:
    out = {}
    for name, fn in list(_tickers):
        try:
            out[name] = fn(con)
        except Exception as e:  # noqa: BLE001
            print(f"[jobs] 巡检 {name} 出错：{type(e).__name__}: {e}")
    return out


def start_scheduler() -> None:
    global _sched
    if _sched is not None or mode() == "off":
        return

    def loop():
        while True:
            try:
                con = db.new_con()
                try:
                    tick(con)
                finally:
                    con.close()
            except Exception as e:  # noqa: BLE001
                print(f"[jobs] 巡检出错：{type(e).__name__}: {e}")
            time.sleep(TICK_SECONDS)

    _sched = threading.Thread(target=loop, name="eeeyse-scheduler", daemon=True)
    _sched.start()
