"""启动检查：1 号任务的 GitHub 快照是否已更新到今天。

- 先补导入：把日报项目已经生成、但还没导入数据库的快照导进来（幂等；只读快照文件）。
- 再判断新鲜度：今天的快照在不在。不在时只给出原因和日志位置，不触发任何采集（ADR-0010）。
- 日报项目的定时任务时间读 config.toml 的 [sources.github_ai] daily_at，默认 09:30。
"""
from __future__ import annotations

import sqlite3
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from eeeyse.core import db
from eeeyse.core.config import Config
from eeeyse.data.sources.github import ingest
from eeeyse.data.sources.github.cards import MODULE

DEFAULT_DAILY_AT = "09:30"


def _daily_at(cfg: Config) -> str:
    return str(((cfg.sources or {}).get("github_ai") or {}).get("daily_at") or DEFAULT_DAILY_AT)


def _log_path(cfg: Config, day: str) -> Path:
    """日报项目的当日运行日志：<项目>/logs/run-<日期>.log（快照目录是 <项目>/data/snapshots）。"""
    return cfg.snapshots.parent.parent / "logs" / f"run-{day}.log"


def check(con: sqlite3.Connection, cfg: Config, now: datetime | None = None) -> dict:
    """返回 {status, today, latest, imported, message}；status 为 ok / waiting / behind / no_source / error。"""
    now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    today = now.date().isoformat()
    out = {"today": today, "latest": None, "imported": [], "status": "ok", "message": ""}
    # 只读交付状态，不依赖采集包；启动插件在后台独立推进。
    acquisition = cfg.root / "data" / "acquire" / "github-daily.json"
    try:
        value = json.loads(acquisition.read_text(encoding="utf-8"))
        out["acquisition"] = value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        out["acquisition"] = {}
    if not cfg.snapshots.is_dir():
        reason = out["acquisition"].get("message") or "请在设置页配置 GitHub token，采集插件会在后台补齐"
        out.update(status="no_source", message=f"尚无快照目录 {cfg.snapshots}；{reason}")
        return out
    try:
        res = ingest.ingest_all(con, cfg)
    except ingest.IngestError as e:
        out.update(status="error", message=f"导入快照失败：{e}")
        db.event(con, "startup.freshness", None, status="error", error=str(e)[:200])
        con.commit()
        return out
    out["imported"] = [name for name, st in res.items() if st in ("imported", "replaced")]
    out["latest"] = con.execute("SELECT max(day) FROM snapshot WHERE module=?", (MODULE,)).fetchone()[0]
    at = _daily_at(cfg)
    got = f"补导入 {len(out['imported'])} 份快照；" if out["imported"] else ""
    if out["latest"] == today:
        out["message"] = got + f"数据已是今天（{today}）"
    elif now.strftime("%H:%M") < at:
        out.update(status="waiting", message=got + f"今天的定时任务（{at}）还没到点，当前最新数据是 {out['latest']}")
    else:
        log = _log_path(cfg, today)
        tail = ""
        if log.exists():
            lines = [x for x in log.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
            tail = f"；日志最后一行：{lines[-1][:120]}" if lines else ""
        out.update(status="behind",
                   message=got + f"今天（{today}）的快照还没生成，当前最新是 {out['latest']}。定时任务每天 {at} 运行，"
                           f"可能还在跑或失败了，日志 {log}{tail}。"
                           + (out["acquisition"].get("message") or "采集插件将在后台补齐，请在设置页确认 GitHub token"))
    db.event(con, "startup.freshness", None, status=out["status"], latest=out["latest"], imported=len(out["imported"]))
    con.commit()
    return out
