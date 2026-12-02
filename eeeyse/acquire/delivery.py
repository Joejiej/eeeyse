"""把 Evidence 组装成任务交付批次。

本层不写入热点表，也不调用具体任务流水线；它只生成稳定的
``eeeyse.signals/1`` 文档，交给现有热点交付接口或文件 inbox。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, UTC

from .evidence import Evidence

SIGNALS_SCHEMA = "eeeyse.signals/1"


def _period(value: str | None = None) -> str:
    if value:
        return value[:10]
    return datetime.now(UTC).astimezone().date().isoformat()


def to_signal(ev: Evidence, *, channel: str | None = None, tier: int | None = None,
              kind: str | None = None) -> dict:
    """把一条 Evidence 映射为一个信号，保留原始证据引用。"""
    meta = dict(ev.meta or {})
    metrics = {k: v for k, v in meta.items() if k in {"score", "comments", "points", "stars"}
               and isinstance(v, (int, float)) and not isinstance(v, bool)}
    kind = kind or ev.kind
    kind = {"article": "media", "page": "media", "release": "official"}.get(kind, kind)
    if kind not in {"paper", "official", "media", "community", "leaderboard", "repo"}:
        kind = "media"
    return {
        "url": ev.url,
        "title": ev.title or ev.url,
        "source": meta.get("source_name") or ev.source,
        "channel": channel or meta.get("channel") or ev.source,
        "kind": kind,
        "published": meta.get("published"),
        "summary": ev.excerpt[:2000],
        "excerpt": ev.excerpt[:4096],
        "metrics": metrics,
        "evidence_id": ev.id,
        "evidence_sha256": ev.sha256,
        "tier": tier if tier is not None else meta.get("tier"),
    }


def batch(request_id: str, evidence: list[Evidence], *, period: str | None = None,
          batch_id: str | None = None, produced_at: str | None = None,
          channel: str | None = None, tier: int | None = None,
          kind: str | None = None) -> dict:
    """生成可交给 ``hot.receive`` 的信号批次。"""
    p = _period(period)
    if not batch_id:
        digest = hashlib.sha256((request_id + "\n" + p + "\n" + "\n".join(e.id for e in evidence)).encode()).hexdigest()[:16]
        batch_id = f"acq-{p}-{digest}"
    return {"schema": SIGNALS_SCHEMA, "request_id": request_id, "batch_id": batch_id,
            "period": p, "produced_at": produced_at or datetime.now(UTC).astimezone().isoformat(timespec="seconds"),
            "signals": [to_signal(e, channel=channel, tier=tier, kind=kind) for e in evidence]}
