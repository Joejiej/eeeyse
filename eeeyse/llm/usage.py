"""模型调用记录与汇总（用量监控）。"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from eeeyse.core.db import now


def record(con: sqlite3.Connection, *, role: str, purpose: str, runtime: str, provider_id: str | None, model: str | None,
           ok: bool, latency_ms: int | None = None, tokens_in: int | None = None, tokens_out: int | None = None,
           cost_usd: float | None = None, attempt: int = 1, is_fallback: bool = False, error: str | None = None,
           task_id: str | None = None) -> None:
    with con:
        con.execute(
            "INSERT INTO llm_call(at,role,purpose,task_id,runtime,provider_id,model,ok,latency_ms,tokens_in,tokens_out,"
            "cost_usd,attempt,is_fallback,error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (now(), role, purpose, task_id, runtime, provider_id, model, 1 if ok else 0, latency_ms, tokens_in, tokens_out,
             cost_usd, attempt, 1 if is_fallback else 0, (error or "")[:300] or None))


def _agg(rows) -> dict:
    calls = len(rows)
    ok = sum(r["ok"] for r in rows)
    lat = [r["latency_ms"] for r in rows if r["ok"] and r["latency_ms"] is not None]
    cost = [r["cost_usd"] for r in rows if r["cost_usd"] is not None]
    return {"calls": calls, "ok": ok, "fail": calls - ok,
            "tokens_in": sum(r["tokens_in"] or 0 for r in rows), "tokens_out": sum(r["tokens_out"] or 0 for r in rows),
            "cost_usd": round(sum(cost), 6) if cost else None,
            "avg_latency_ms": int(sum(lat) / len(lat)) if lat else None}


def summary(con: sqlite3.Connection, days: int = 7) -> dict:
    days = max(1, min(int(days), 90))
    since = (datetime.now().astimezone() - timedelta(days=days)).isoformat(timespec="seconds")
    rows = con.execute("SELECT * FROM llm_call WHERE at >= ? ORDER BY at", (since,)).fetchall()

    def group(key):
        g: dict[str, list] = {}
        for r in rows:
            g.setdefault(key(r), []).append(r)
        return g

    by_day = {k: _agg(v) for k, v in sorted(group(lambda r: r["at"][:10]).items())}
    by_role = sorted(({"role": k, **_agg(v)} for k, v in group(lambda r: r["role"]).items()), key=lambda x: -x["calls"])
    by_model = sorted(({"provider_id": k.split("|")[0], "model": k.split("|")[1], **_agg(v)}
                       for k, v in group(lambda r: f"{r['provider_id']}|{r['model']}").items()), key=lambda x: -x["calls"])
    by_purpose = {k: _agg(v) for k, v in group(lambda r: r["purpose"]).items()}
    recent = [dict(r) for r in rows[-20:]][::-1]
    return {"days": days, "since": since, "total": _agg(rows), "by_day": by_day, "by_role": by_role,
            "by_model": by_model, "by_purpose": by_purpose, "recent": recent}
