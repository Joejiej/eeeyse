"""采集执行器：配置 → 抓取 → 证据入库 → 日志与源健康。

与 evidence.py 的分工：
- evidence.py 负责「内容怎么存」（内容寻址、TTL、检索）；
- collect.py 负责「什么时候抓、抓什么、失败怎么记」。
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from ..config import Config
from ..db import now
from . import catalog, sources
from .evidence import EvidenceStore


def sync_sources(con: sqlite3.Connection, cfg: Config) -> dict[str, dict]:
    """把 config.toml 中带 type 的 [sources.*] 同步进 source 表（幂等）。"""
    entries = {sid: sc for sid, sc in (cfg.sources or {}).items() if isinstance(sc, dict) and sc.get("type")}
    for sid, sc in entries.items():
        con.execute(
            "INSERT INTO source(id,type,label,enabled,config,updated_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET type=excluded.type,label=excluded.label,"
            "enabled=excluded.enabled,config=excluded.config,updated_at=excluded.updated_at",
            (sid, sc["type"], sc.get("label", sid), 1 if sc.get("enabled", True) else 0,
             json.dumps(sc, ensure_ascii=False), now()),
        )
    con.commit()
    return entries


def _repos_from_board(path: str, n: int) -> list[str]:
    """从日报项目的 board.json 取当日项目名，供 gh-releases 自动跟进。"""
    data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    names: list[str] = []
    for key in ("top", "growth"):
        for r in data.get(key, []):
            name = r.get("full_name")
            if name and name not in names:
                names.append(name)
    return names[:n]


def _prepare(sc: dict, cfg, source_id: str = "") -> dict:
    """源配置的动态补全：repos 可由当日榜单生成，避免手工维护列表。"""
    sc = dict(sc)
    definition = catalog.CATALOG_BY_ID.get(str(sc.get("channel") or source_id))
    if definition:
        sc.setdefault("channel", definition.id)
        sc.setdefault("source_name", definition.name)
        sc.setdefault("tier", definition.tier)
        sc.setdefault("kind", definition.kind)
        sc.setdefault("item_kind", definition.kind)
    if sc.get("repos_from_board"):
        board = sc.get("board_json")
        if not board:
            board = cfg.board
        if board:
            try:
                derived = _repos_from_board(board, int(sc.get("top_n", 10)))
                if derived:
                    sc["repos"] = derived          # 榜单优先
            except (OSError, ValueError, json.JSONDecodeError):
                pass                                # 榜单缺失时保留配置里的兜底列表
    return sc


def _fetch(adapter, sc: dict) -> tuple[list[sources.Item], int]:
    """按源配置重试；适配器本身不负责调度策略。"""
    retries = max(0, min(int(sc.get("retries", 2)), 5))
    delay = max(0.0, min(float(sc.get("retry_backoff", 0.5)), 30.0))
    last = None
    for attempt in range(1, retries + 2):
        try:
            items = adapter.fetch()
            cap = int(sc.get("max_items", 0) or 0)
            return (items[:cap] if cap > 0 else items), attempt
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt <= retries and delay:
                time.sleep(delay * (2 ** (attempt - 1)))
    raise last or RuntimeError("采集失败")


def _save_evidence(con: sqlite3.Connection, store: EvidenceStore, source_id: str, it: sources.Item):
    ev = store.put(source=source_id, kind=it.kind, url=it.url, content=it.content,
                   title=it.title, confidence=it.confidence, ttl_days=it.ttl_days,
                   license=it.license, http_status=it.http_status, content_type=it.content_type,
                   meta=it.meta)
    cur = con.execute(
        "INSERT OR IGNORE INTO evidence(id,source,kind,url,title,excerpt,content_ref,sha256,"
        "fetched_at,confidence,ttl_days,license,http_status,content_type,meta) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ev.id, source_id, it.kind, it.url, it.title, ev.excerpt, ev.content_ref, ev.sha256,
         ev.fetched_at, ev.confidence, ev.ttl_days, it.license, it.http_status, it.content_type,
         json.dumps(it.meta, ensure_ascii=False) if it.meta else None),
    )
    return ev, cur.rowcount == 1


def run(con: sqlite3.Connection, cfg: Config, only: str | None = None) -> dict:
    sync_sources(con, cfg)
    rows = con.execute("SELECT id,type,enabled,config FROM source ORDER BY id").fetchall()
    store = EvidenceStore(cfg.root / "data")
    results = {}

    for row in rows:
        sid = row["id"]
        if only and sid != only:
            continue
        if not row["enabled"]:
            results[sid] = {"status": "disabled", "items": 0}
            continue

        sc = _prepare(json.loads(row["config"] or "{}"), cfg, sid)
        t0 = time.time()
        attempts = 1
        try:
            adapter = sources.build(sid, row["type"], sc)
            items, attempts = _fetch(adapter, sc)
        except Exception as exc:  # 单源失败不影响其它源
            msg = f"{type(exc).__name__}: {exc}"
            ms = int((time.time() - t0) * 1000)
            con.execute("INSERT INTO fetch_log(at,source,url,status,items,bytes,ms,cached,error) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (now(), sid, sc.get("url", ""), 0, 0, 0, ms, 0, msg))
            con.execute("UPDATE source SET last_run=?,last_status='failed',last_error=?,"
                        "fail_streak=fail_streak+1,updated_at=? WHERE id=?",
                        (now(), msg, now(), sid))
            con.commit()
            results[sid] = {"status": "failed", "items": 0, "error": msg, "ms": ms,
                            "attempts": attempts}
            continue

        saved = 0
        new_items = 0
        for it in items:
            try:
                _, inserted = _save_evidence(con, store, sid, it)
                saved += 1
                new_items += int(inserted)
            except Exception as exc:  # 单条失败不影响整批
                con.execute("INSERT INTO fetch_log(at,source,url,status,items,bytes,ms,cached,error) "
                            "VALUES (?,?,?,?,?,?,?,?,?)",
                            (now(), sid, it.url, 0, 0, 0, 0, 0, f"{type(exc).__name__}: {exc}"))

        ms = int((time.time() - t0) * 1000)
        size = sum(len(it.content.encode("utf-8")) for it in items)
        con.execute("INSERT INTO fetch_log(at,source,url,status,items,bytes,ms,cached,error) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (now(), sid, sc.get("url", ""), items[0].http_status if items else 0,
                     saved, size, ms, int(bool(items) and new_items == 0), None))
        con.execute("UPDATE source SET last_run=?,last_status=?,last_error=NULL,fail_streak=0,"
                    "updated_at=? WHERE id=?",
                    (now(), "ok" if saved == len(items) else "partial", now(), sid))
        con.commit()
        results[sid] = {"status": "ok" if saved == len(items) else "partial",
                        "items": saved, "new": new_items, "ms": ms, "attempts": attempts}

    con.commit()
    return results


def health(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute(
        "SELECT s.id,s.type,s.label,s.enabled,s.last_run,s.last_status,s.last_error,s.fail_streak,"
        "(SELECT count(*) FROM evidence e WHERE e.source=s.id) AS evidence "
        "FROM source s ORDER BY s.id").fetchall()
    return [dict(r) for r in rows]


def recent(con: sqlite3.Connection, limit: int = 20) -> list[dict]:
    rows = con.execute(
        "SELECT id,source,kind,title,url,excerpt,fetched_at,confidence FROM evidence "
        "ORDER BY fetched_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def search(con: sqlite3.Connection, cfg: Config, q: str, limit: int = 20,
           source: str | None = None) -> list[dict]:
    """证据检索：先按内容找（EvidenceStore），再回库补元数据。"""
    q = (q or "").strip()
    if not q:
        return recent(con, limit)
    store = EvidenceStore(cfg.root / "data")
    hits = store.search(q, limit=max(limit * 3, 30))
    ids = [h.id for h in hits]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    sql = (f"SELECT id,source,kind,title,url,excerpt,fetched_at,confidence FROM evidence "
           f"WHERE id IN ({marks})")
    params: list = list(ids)
    if source:
        sql += " AND source=?"
        params.append(source)
    rows = {r["id"]: dict(r) for r in con.execute(sql, params).fetchall()}
    return [rows[i] for i in ids if i in rows][:limit]
