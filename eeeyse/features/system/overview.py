"""概览页数据：模块状态、模型配置进度、运行时。只读。"""
from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

from eeeyse import __version__
from eeeyse.llm import settings
from eeeyse.core.config import Config

RUNTIMES = [
    ("opencode", "OpenCode", ["/opt/homebrew/bin/opencode"], "除领域专家外的角色"),
    ("hermes", "Hermes Agent", [str(Path.home() / ".local/bin/hermes")], "领域专家"),
    ("ollama", "Ollama", ["/opt/homebrew/bin/ollama"], "嵌入模型"),
]


def _runtime(cmd: str, candidates: list[str]) -> str | None:
    found = shutil.which(cmd)
    if found:
        return found
    return next((c for c in candidates if Path(c).exists()), None)


def build(con: sqlite3.Connection, cfg: Config) -> dict:
    snaps = con.execute("SELECT day, captured_at, universe_size FROM snapshot WHERE module='github-ai' ORDER BY day").fetchall()
    last_ok = con.execute("SELECT at, payload FROM event WHERE kind='ingest' ORDER BY id DESC LIMIT 1").fetchone()
    last_err = con.execute("SELECT at, payload FROM event WHERE kind='ingest.error' ORDER BY id DESC LIMIT 1").fetchone()
    err = None
    if last_err and (not last_ok or last_err["at"] > last_ok["at"]):
        err = {"at": last_err["at"], "msg": (json.loads(last_err["payload"] or "{}")).get("msg")}
    module = {
        "id": "github-ai", "name": "GitHub AI / Agent 项目",
        "desc": "GitHub AI 示例任务：本机采集每日公开仓库快照与 README，配置 GitHub token 后自动更新。",
        "source": str(cfg.snapshots), "source_ok": cfg.snapshots.is_dir(),
        "source_files": len(list(cfg.snapshots.glob("*.json"))) if cfg.snapshots.is_dir() else 0,
        "snapshots": len(snaps),
        "first_day": snaps[0]["day"] if snaps else None,
        "last_day": snaps[-1]["day"] if snaps else None,
        "last_captured": snaps[-1]["captured_at"] if snaps else None,
        "universe": snaps[-1]["universe_size"] if snaps else None,
        "repos": con.execute("SELECT count(*) FROM repo").fetchone()[0],
        "last_ingest": last_ok["at"] if last_ok else None,
        "error": err,
        "daily_url": cfg.daily_url,
    }
    s = settings.snapshot(con)
    configured = [p for p in s["providers"] if p["enabled"] and (p["key_set"] or not p["needs_key"])]
    assigned = [r for r in s["roles"] if r["provider_id"] and r["model"]]
    return {
        "version": __version__,
        "modules": [module],
        "models": {
            "providers_configured": len(configured), "providers_total": len(s["providers"]),
            "providers_tested_ok": sum(1 for p in configured if p["test"] and p["test"]["ok"]),
            "roles_assigned": len(assigned), "roles_total": len(s["roles"]),
            "roles_missing": [r["name"] for r in s["roles"] if not (r["provider_id"] and r["model"])],
        },
        "runtimes": [{"id": i, "name": n, "path": _runtime(i, c), "for": f} for i, n, c, f in RUNTIMES],
        "db": str(cfg.db),
    }
