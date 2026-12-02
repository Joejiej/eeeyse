"""SQLite 连接与迁移。WAL 模式；按需加载 sqlite-vec。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, UTC
from pathlib import Path

from eeeyse.core import config as _config
from eeeyse.core.config import Config


def now() -> str:
    return datetime.now(UTC).astimezone().isoformat(timespec="seconds")


def connect(cfg: Config, path: Path | None = None, vec: bool = False) -> sqlite3.Connection:
    p = Path(path or cfg.db)
    p.parent.mkdir(parents=True, exist_ok=True)
    # FastAPI 会在线程池的不同线程里执行依赖（打开连接）和接口函数；每个请求独占一个连接、不会被并发使用，
    # 所以关闭同线程检查是安全的。
    con = sqlite3.connect(p, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    if vec:
        import sqlite_vec
        con.enable_load_extension(True)
        sqlite_vec.load(con)
        con.enable_load_extension(False)
    return con


def migrate(con: sqlite3.Connection, cfg: Config) -> list[str]:
    con.execute("CREATE TABLE IF NOT EXISTS schema_version (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
    done = {r[0] for r in con.execute("SELECT name FROM schema_version")}
    applied = []
    for f in sorted(cfg.migrations.glob("*.sql")):
        if f.name in done:
            continue
        with con:
            con.executescript(f.read_text(encoding="utf-8"))
            con.execute("INSERT INTO schema_version VALUES (?, ?)", (f.name, now()))
        applied.append(f.name)
    return applied


def event(con: sqlite3.Connection, kind: str, subject: str | None = None, **payload) -> None:
    con.execute("INSERT INTO event(at, kind, subject, payload) VALUES (?,?,?,?)",
                (now(), kind, subject, json.dumps(payload, ensure_ascii=False) if payload else None))


def new_con() -> sqlite3.Connection:
    """新开一个已迁移的连接：后台作业、线程里用（请求内用 core.web.get_con）。"""
    cfg = _config.load()
    con = connect(cfg)
    migrate(con, cfg)
    return con
