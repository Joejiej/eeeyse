"""GitHub 数据源（L2）：1 号任务的模块编号、分类名，以及数据来源目录里只读的速读卡（summaries.json / summaries.en.json）。"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

MODULE = "github-ai"
CAT = {"model": "模型领域", "agent": "Agent / 工具", "semi": "AI 相关"}
CARD_FIELDS = ("tagline", "what", "highlights", "audience", "caution")


@lru_cache(maxsize=8)
def _load_json(path: str, mtime: float) -> dict:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def summaries(cfg, lang: str = "zh") -> dict:
    p = Path(cfg.summaries_dir) / ("summaries.json" if lang == "zh" else "summaries.en.json")
    try:
        return _load_json(str(p), p.stat().st_mtime)
    except OSError:
        return {}


def card(cfg, name: str) -> dict | None:
    s = summaries(cfg).get(name)
    if not isinstance(s, dict):
        return None
    return {k: s.get(k) for k in CARD_FIELDS if s.get(k)}
