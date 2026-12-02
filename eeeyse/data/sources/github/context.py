"""GitHub 数据源（L2）：给主管、分析、编辑、专家看的当日榜单上下文（纯文本）。"""
from __future__ import annotations

import json
import sqlite3

from eeeyse.core import config
from eeeyse.data.sources.github import boards


def _summaries(cfg) -> dict:
    p = cfg.summaries_dir / "summaries.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def data_context(con: sqlite3.Connection, module: str = "github-ai", n: int = 8) -> str:
    cfg = config.load()
    try:
        d = boards.daily(con, cfg, module=module)
    except LookupError:
        return "<data_context>\nNo snapshot has been imported for this module yet.\n</data_context>"
    sums = _summaries(cfg)
    cat = {"model": "模型", "agent": "Agent/工具", "semi": "AI 相关"}

    def line(r: dict, growth: bool) -> str:
        tl = (sums.get(r["full_name"]) or {}).get("tagline") or (r.get("description") or "")[:80]
        g = f"今日 +{r['delta']}" if r.get("delta") is not None else ""
        return (f"{r['rank']}. {r['full_name']} | {cat.get(r['category'], r['category'] or '?')} | ★{r['stars']}"
                + (f" | {g}" if g else "") + (f" ({r['growth_pct']}%)" if growth and r.get("growth_pct") else "")
                + f" | {r['url']} | {tl}")

    mode = ("growth = star change since the previous snapshot " + str(d["baseline_date"])
            if d["growth_mode"] == "snapshot_delta" else "growth = average stars per day for repositories created recently")
    return ("<data_context>\n"
            f"Module: GitHub AI / Agent projects. Latest snapshot: {d['date']} (captured {d['captured_at'][:16]}), "
            f"candidate repositories: {d['universe_size']}; {mode}.\n"
            "Fastest-growing today (rank. repo | category | total stars | growth | url | one-line summary):\n"
            + "\n".join(line(r, True) for r in d["growth"][:n]) +
            "\n\nMost-starred overall:\n" + "\n".join(line(r, False) for r in d["top"][:n // 2 + 1]) +
            "\n</data_context>")
