"""Evidence：采集与取数的统一单位。

- 正文不进数据库：按 sha256 内容寻址写到 data/cache/evidence/<id>.md；
- 元数据放同名 .json，便于扫描重建索引；
- id = sha256(source + url + content)[:12]，内容变则 id 变，天然去重。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, UTC
from pathlib import Path

CONFIDENCE = ("high", "medium", "low")


def _now() -> datetime:
    return datetime.now(UTC).astimezone()


@dataclass(frozen=True)
class Evidence:
    id: str
    source: str
    kind: str
    url: str
    title: str
    excerpt: str
    content_ref: str
    sha256: str
    fetched_at: str
    confidence: str
    ttl_days: int
    license: str = ""
    http_status: int = 0
    content_type: str = ""
    meta: dict | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class EvidenceStore:
    def __init__(self, root: Path):
        self.dir = Path(root) / "cache" / "evidence"
        self.dir.mkdir(parents=True, exist_ok=True)

    def _id(self, source: str, url: str, content: str) -> str:
        h = hashlib.sha256()
        h.update(f"{source}\n{url}\n{content}".encode())
        return h.hexdigest()[:12]

    def put(self, *, source: str, kind: str, url: str, content: str,
            title: str = "", excerpt: str = "", confidence: str = "medium",
            ttl_days: int = 30, license: str = "", http_status: int = 200,
            content_type: str = "text/markdown", meta: dict | None = None) -> Evidence:
        if confidence not in CONFIDENCE:
            raise ValueError(f"confidence 必须是 {CONFIDENCE}")
        eid = self._id(source, url, content)
        blob = self.dir / f"{eid}.md"
        meta_path = self.dir / f"{eid}.json"
        if blob.exists() and meta_path.exists():
            return self.get(eid)

        blob.write_text(content, encoding="utf-8")
        ev = Evidence(
            id=eid, source=source, kind=kind, url=url, title=title,
            excerpt=excerpt or re.sub(r"\s+", " ", content).strip()[:240],
            content_ref=str(blob.relative_to(self.dir.parent.parent)),
            sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            fetched_at=_now().isoformat(timespec="seconds"),
            confidence=confidence, ttl_days=ttl_days, license=license or "",
            http_status=http_status, content_type=content_type, meta=dict(meta or {}),
        )
        meta_path.write_text(json.dumps(ev.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        return ev

    def get(self, eid: str) -> Evidence | None:
        meta = self.dir / f"{eid}.json"
        if not meta.exists():
            return None
        return Evidence(**json.loads(meta.read_text(encoding="utf-8")))

    def content(self, eid: str) -> str:
        blob = self.dir / f"{eid}.md"
        return blob.read_text(encoding="utf-8") if blob.exists() else ""

    def is_fresh(self, ev: Evidence, now: datetime | None = None) -> bool:
        now = now or _now()
        try:
            fetched = datetime.fromisoformat(ev.fetched_at)
        except ValueError:
            return False
        return now - fetched < timedelta(days=ev.ttl_days)

    def search(self, q: str, limit: int = 20) -> list[Evidence]:
        """朴素的关键词检索；P3 再接入向量与 FTS。"""
        q = q.strip().lower()
        if not q:
            return []
        out = []
        for meta in sorted(self.dir.glob("*.json")):
            try:
                ev = Evidence(**json.loads(meta.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, TypeError):
                continue
            hay = f"{ev.title} {ev.excerpt} {ev.url}".lower()
            if q in hay or q in self.content(ev.id)[:200_000].lower():
                out.append(ev)
            if len(out) >= limit:
                break
        return out

    def stats(self) -> dict:
        metas = list(self.dir.glob("*.json"))
        return {"evidence": len(metas), "bytes": sum(p.stat().st_size for p in self.dir.glob("*.md"))}
