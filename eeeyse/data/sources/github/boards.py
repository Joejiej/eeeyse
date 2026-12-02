"""日榜计算（从数据库读）：总榜、增长榜、三类分榜。口径与现有 collect.compute 一致。"""
from __future__ import annotations

import sqlite3
from datetime import datetime

from eeeyse.core.config import Config

CAT_ORDER = ("model", "agent", "semi")

ROWS_SQL = """
SELECT r.full_name, r.url, r.description, r.language, r.license, r.homepage, r.created_at,
       s.stars, s.forks, s.pushed_at, s.age_days, s.stars_per_day,
       COALESCE(rule.category, s.category) AS category,
       COALESCE(rule.exclude, 0) AS excluded,
       (SELECT group_concat(topic, ',') FROM repo_topic t WHERE t.repo_id = r.id) AS topics
FROM repo_stat s
JOIN repo r ON r.id = s.repo_id
LEFT JOIN repo_rule rule ON rule.full_name = r.full_name
WHERE s.snapshot_id = ? AND s.in_pool = ?
"""


def _rows(con: sqlite3.Connection, sid: int, in_pool: int) -> list[dict]:
    out = []
    for row in con.execute(ROWS_SQL, (sid, in_pool)):
        d = dict(row)
        d["topics"] = d["topics"].split(",") if d["topics"] else []
        out.append(d)
    return out


def _rank(rows: list[dict]) -> list[dict]:
    return [dict(r, rank=i + 1) for i, r in enumerate(rows)]


def daily(con: sqlite3.Connection, cfg: Config, day: str | None = None, module: str = "github-ai") -> dict:
    snaps = con.execute("SELECT id, day, captured_at, universe_size FROM snapshot WHERE module=? ORDER BY day",
                        (module,)).fetchall()
    if not snaps:
        raise LookupError("没有快照")
    cur = next((s for s in snaps if s["day"] == day), None) if day else snaps[-1]
    if cur is None:
        raise LookupError(f"没有 {day} 的快照")
    prev = next((s for s in reversed(snaps) if s["day"] < cur["day"]), None)

    repos = [r for r in _rows(con, cur["id"], 1) if not r["excluded"]]
    by_stars = sorted(repos, key=lambda x: (-x["stars"], x["full_name"]))
    mode = "snapshot_delta" if prev else "new_repo_velocity"
    new_repos: list[dict] = []
    if prev:
        before = {r["full_name"]: r["stars"] for r in _rows(con, prev["id"], 1)}
        for r in repos:
            old = before.get(r["full_name"])
            if old is not None:
                r["delta"] = r["stars"] - old
                r["growth_pct"] = round(100 * r["delta"] / old, 2) if old else 0
        growth_pool = [r for r in by_stars if r.get("delta") is not None]
    else:
        new_repos = [r for r in _rows(con, cur["id"], 0) if not r["excluded"]]
        for g in new_repos:
            g["delta"] = round(g["stars_per_day"] or 0)
        growth_pool = sorted(new_repos, key=lambda x: (-(x["stars_per_day"] or 0), x["full_name"]))

    n = cfg.top_n
    top = _rank(by_stars[:n])
    growth = _rank(sorted(growth_pool, key=lambda x: -x["delta"])[:n])
    cats = {}
    for key in CAT_ORDER:
        pool = [r for r in by_stars if r["category"] == key]
        extra = [g for g in new_repos if g["category"] == key]
        grow = extra + [r for r in pool if r.get("delta") is not None and r not in extra]
        grow.sort(key=lambda x: -x["delta"])
        cats[key] = {"count": len(pool), "top": _rank(pool[:n]), "growth": _rank(grow[:cfg.category_growth_n])}

    prev_hours = None
    if prev:
        t0, t1 = datetime.fromisoformat(prev["captured_at"]), datetime.fromisoformat(cur["captured_at"])
        prev_hours = round((t1 - t0).total_seconds() / 3600, 1)
    return {
        "date": cur["day"], "captured_at": cur["captured_at"], "universe_size": cur["universe_size"],
        "growth_mode": mode, "window_days": cfg.new_window_days,
        "baseline_date": prev["day"] if prev else None,
        "baseline_at": prev["captured_at"][:19].replace("T", " ") if prev else None,
        "prev_hours": prev_hours, "top": top, "growth": growth, "categories": cats,
    }
