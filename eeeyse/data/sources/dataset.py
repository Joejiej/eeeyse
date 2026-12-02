"""数据集（L2，数据源适配器的雏形）：把 1 号任务的 GitHub 快照或通用条目，统一成「冻结在某天」的一组行。

研讨室的分析工具、沙箱输入、领域热点的内部信号共用。调用方负责告诉这里是不是 1 号任务（github=True）。
"""
from __future__ import annotations

import json
import sqlite3

from eeeyse.data.sources import items
from eeeyse.data.sources.github import periods
from eeeyse.data.sources.github.cards import CAT, MODULE

MAX_KEYS = 8


class DatasetError(ValueError):
    pass


def _fmt(n) -> str:
    if n is None:
        return "—"
    n = float(n)
    return f"{n:,.0f}" if abs(n - round(n)) < 1e-9 else f"{n:,.2f}"


# ---------------------------------------------------------------- 数据集（冻结在快照日）

def dataset(con: sqlite3.Connection, wid: str, day: str | None, *, github: bool) -> dict:
    """返回 {kind, day, prev, rows{key: row}, series(keys) -> {key: [[day, v]]}, metric, cats}。"""
    if github:
        snaps = [s for s in periods.snapshots_from_db(con, MODULE) if not day or s["date"] <= day]
        if not snaps:
            raise DatasetError("这个任务在快照日之前没有数据")
        cur = periods._clean(snaps[-1], set(), {})
        prev = periods._clean(snaps[-2], set(), {}) if len(snaps) >= 2 else {}
        rows = {}
        for n, r in cur.items():
            old = prev.get(n)
            d = r["stars"] - old["stars"] if old else None
            rows[n] = {"key": n, "title": n, "url": r.get("url"), "metric": r["stars"], "delta": d,
                       "growth_pct": round(100 * d / old["stars"], 2) if (old and old["stars"]) else None,
                       "category": r.get("category"), "category_label": CAT.get(r.get("category"), r.get("category")),
                       "language": r.get("language"), "license": r.get("license"), "created_at": (r.get("created_at") or "")[:10],
                       "pushed_at": (r.get("pushed_at") or "")[:10], "summary": r.get("description") or "",
                       "topics": r.get("topics") or []}

        def series(keys):
            out = {k: [] for k in keys}
            for s in snaps:
                for r in s["repos"]:
                    if r["full_name"] in out:
                        out[r["full_name"]].append([s["date"], r["stars"]])
            return out
        return {"kind": "github", "day": snaps[-1]["date"], "prev": snaps[-2]["date"] if len(snaps) >= 2 else None,
                "rows": rows, "series": series, "metric": "stars", "metric_label": "Star",
                "cats": dict(CAT), "has_language": True}
    m = items.current(con, wid)
    if m is None:
        raise DatasetError("这个任务还没有数据")
    ps = [r[0] for r in con.execute("SELECT DISTINCT period FROM batch WHERE module_id=? AND status='accepted' ORDER BY period",
                                    (m["id"],)) if not day or r[0] <= day]
    if not ps:
        raise DatasetError("这个任务在快照日之前没有数据")
    p, pp = ps[-1], (ps[-2] if len(ps) >= 2 else None)
    s = m["spec"]
    primary = s["metrics"][0]["name"] if s["metrics"] else None
    cats = {c["id"]: c["label"] for c in s["categories"]}
    rows = {}
    for r in con.execute("SELECT * FROM item WHERE module_id=? AND first_seen<=?", (m["id"], p)):
        val = prv = None
        if primary:
            v = con.execute("SELECT value FROM item_metric WHERE item_id=? AND metric=? AND period=?", (r["id"], primary, p)).fetchone()
            val = v[0] if v else None
            if pp:
                v2 = con.execute("SELECT value FROM item_metric WHERE item_id=? AND metric=? AND period=?", (r["id"], primary, pp)).fetchone()
                prv = v2[0] if v2 else None
        f = json.loads(r["fields"])
        rows[r["key"]] = {"key": r["key"], "title": r["title"], "url": r["url"], "metric": val,
                          "delta": (val - prv) if (val is not None and prv is not None) else None,
                          "growth_pct": round(100 * (val - prv) / prv, 2) if (val is not None and prv) else None,
                          "category": r["category"], "category_label": cats.get(r["category"], r["category"] or "未分类"),
                          "language": None, "license": f.get("license"), "created_at": (r["time"] or "")[:10],
                          "pushed_at": "", "summary": r["summary"] or "", "topics": [], "relevance": r["relevance"]}

    def series(keys):
        out = {k: [] for k in keys}
        if not primary:
            return out
        for k in keys:
            row = con.execute("SELECT id FROM item WHERE module_id=? AND key=?", (m["id"], k)).fetchone()
            if row:
                out[k] = [[x[0], x[1]] for x in con.execute(
                    "SELECT period, value FROM item_metric WHERE item_id=? AND metric=? AND period<=? ORDER BY period", (row["id"], primary, p))]
        return out
    label = s["metrics"][0]["label"] if s["metrics"] else "指标"
    return {"kind": "generic", "day": p, "prev": pp, "rows": rows, "series": series, "metric": primary,
            "metric_label": label, "cats": cats, "has_language": False}


def snapshot_day(con: sqlite3.Connection, wid: str, *, github: bool) -> str | None:
    try:
        return dataset(con, wid, None, github=github)["day"]
    except DatasetError:
        return None


def resolve(ds: dict, names: list) -> tuple[list[str], list[str]]:
    """名字 → 主键（主键、标题、仓库名都认，大小写不敏感）。返回 (找到的, 没找到的)。"""
    idx = {}
    for k, r in ds["rows"].items():
        for a in (k, r["title"], (r.get("url") or "")):
            if a:
                idx.setdefault(str(a).lower(), k)
    found, missing = [], []
    for n in names[:MAX_KEYS]:
        k = idx.get(str(n).strip().lower())
        (found if k else missing).append(k or str(n))
    return list(dict.fromkeys(found)), missing


def overview(ds: dict, n: int = 10) -> str:
    rows = sorted(ds["rows"].values(), key=lambda r: (r["delta"] if r["delta"] is not None else -1e18, r["metric"] or 0), reverse=True)[:n]
    counts: dict[str, int] = {}
    for r in ds["rows"].values():
        counts[r["category_label"]] = counts.get(r["category_label"], 0) + 1
    lines = [f"- {r['key']} | {r['category_label']} | {ds['metric_label']} {_fmt(r['metric'])}"
             + (f"（较上期 {r['delta']:+,.0f}）" if r["delta"] is not None else "") + (f" | {r['summary'][:100]}" if r["summary"] else "")
             for r in rows]
    return (f"Data snapshot {ds['day']}" + (f" (previous {ds['prev']})" if ds["prev"] else "") + f": {len(ds['rows'])} items; by category "
            + "，".join(f"{k} {v}" for k, v in counts.items()) + ".\nTop by change:\n" + "\n".join(lines))
