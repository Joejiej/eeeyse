"""快照 JSON → SQLite。幂等：同内容重复导入不变；同一天重新采集（采集时间更晚）自动替换；
采集时间未更新而内容不同则拒收（除非 --force）。"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
import sqlite3
from pathlib import Path

from eeeyse.core.config import Config
from eeeyse.core.db import event, now

CATS = {"model", "agent", "semi"}


class IngestError(Exception):
    pass


def file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def validate(snap: dict, src: Path) -> None:
    for k in ("date", "captured_at", "repos"):
        if k not in snap:
            raise IngestError(f"{src.name}: 缺字段 {k}")
    for i, r in enumerate(snap["repos"] + (snap.get("fresh") or [])):
        for k in ("full_name", "url", "stars"):
            if k not in r:
                raise IngestError(f"{src.name}: 第 {i} 条缺字段 {k}")
        if not isinstance(r["stars"], int) or r["stars"] < 0:
            raise IngestError(f"{src.name}: {r['full_name']} stars 非法")


def sync_rules(con: sqlite3.Connection, cfg: Config) -> int:
    """把 data/config.json 的排除名单与分类覆盖同步到 repo_rule（以文件为准）。"""
    if not cfg.legacy_config.exists():
        return 0
    raw = json.loads(cfg.legacy_config.read_text(encoding="utf-8"))
    rules: dict[str, dict] = {}
    for name, reason in (raw.get("exclude") or {}).items():
        rules.setdefault(name, {"exclude": 0, "category": None, "reason": ""})
        rules[name].update(exclude=1, reason=reason)
    for name, cat in (raw.get("category_overrides") or {}).items():
        rules.setdefault(name, {"exclude": 0, "category": None, "reason": "分类覆盖"})
        rules[name]["category"] = cat if cat in CATS else None
    with con:
        con.execute("DELETE FROM repo_rule")
        con.executemany("INSERT INTO repo_rule VALUES (?,?,?,?,?)",
                        [(n, r["exclude"], r["category"], r["reason"], now()) for n, r in rules.items()])
    return len(rules)


def _upsert_repo(con: sqlite3.Connection, r: dict, day: str) -> int:
    row = con.execute("SELECT id, first_seen, last_seen FROM repo WHERE full_name=?", (r["full_name"],)).fetchone()
    fields = (r["url"], r.get("description"), r.get("language"), r.get("license"), r.get("homepage"), r.get("created_at"))
    if row is None:
        cur = con.execute(
            "INSERT INTO repo(full_name,url,description,language,license,homepage,created_at,first_seen,last_seen)"
            " VALUES (?,?,?,?,?,?,?,?,?)", (r["full_name"], *fields, day, day))
        rid = cur.lastrowid
    else:
        rid = row["id"]
        if day >= row["last_seen"]:   # 慢变字段取最新一天
            con.execute("UPDATE repo SET url=?,description=?,language=?,license=?,homepage=?,created_at=?,last_seen=? WHERE id=?",
                        (*fields, day, rid))
        if day < row["first_seen"]:
            con.execute("UPDATE repo SET first_seen=? WHERE id=?", (day, rid))
    if day >= (row["last_seen"] if row else day):
        con.execute("DELETE FROM repo_topic WHERE repo_id=?", (rid,))
        con.executemany("INSERT OR IGNORE INTO repo_topic VALUES (?,?)", [(rid, t) for t in (r.get("topics") or [])])
    return rid


def ingest_file(con: sqlite3.Connection, src: Path, module: str = "github-ai", force: bool = False) -> str:
    snap = json.loads(src.read_text(encoding="utf-8"))
    validate(snap, src)
    sha = file_sha(src)
    day = snap["date"]
    old = con.execute("SELECT id, source_sha, captured_at FROM snapshot WHERE module=? AND day=?",
                      (module, day)).fetchone()
    if old and old["source_sha"] == sha:
        return "unchanged"
    # 同一天重新采集（采集时间更晚）是正常的，直接替换；采集时间没变或更早却内容不同，才拒收
    recaptured = bool(old) and datetime.fromisoformat(snap["captured_at"]) > datetime.fromisoformat(old["captured_at"])
    if old and not (force or recaptured):
        raise IngestError(f"{day} 已导入且内容不同，但采集时间没有更新（用 --force 覆盖）")
    with con:
        if old:
            con.execute("DELETE FROM repo_stat WHERE snapshot_id=?", (old["id"],))
            con.execute("DELETE FROM snapshot WHERE id=?", (old["id"],))
        sid = con.execute(
            "INSERT INTO snapshot(module,day,captured_at,universe_size,source_file,source_sha,imported_at) VALUES (?,?,?,?,?,?,?)",
            (module, day, snap["captured_at"], snap.get("universe_size", len(snap["repos"])), str(src), sha, now())).lastrowid
        for in_pool, rows in ((1, snap["repos"]), (0, snap.get("fresh") or [])):
            for r in rows:
                rid = _upsert_repo(con, r, day)
                cat = r.get("category") if r.get("category") in CATS else "semi"
                con.execute("INSERT OR REPLACE INTO repo_stat VALUES (?,?,?,?,?,?,?,?,?)",
                            (sid, rid, r["stars"], r.get("forks"), r.get("pushed_at"), cat, in_pool,
                             r.get("age_days"), r.get("stars_per_day")))
        event(con, "ingest", day, module=module, repos=len(snap["repos"]), fresh=len(snap.get("fresh") or []),
              replaced=bool(old), recaptured=recaptured, captured_at=snap["captured_at"])
    return "replaced" if old else "imported"


def ingest_all(con: sqlite3.Connection, cfg: Config, force: bool = False) -> dict[str, str]:
    sync_rules(con, cfg)
    return {p.name: ingest_file(con, p, force=force) for p in sorted(cfg.snapshots.glob("*.json"))}
