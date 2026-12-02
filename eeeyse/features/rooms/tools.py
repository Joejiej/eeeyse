"""研讨室 A 档试验：只读分析工具（《研讨室-设计》§3.4.2）。

只读开室日的数据快照：1 号任务读 GitHub 快照（人工规则已应用），自动构建的任务读通用数据层。
工具：compare / series / filter / category_stats。返回组件（表格、数字）+ 给专家解读用的纯文本摘要。
"""
from __future__ import annotations

import sqlite3

from eeeyse.core import genui
from eeeyse.data.sources import dataset as _ds
from eeeyse.data.sources.dataset import MAX_KEYS, DatasetError  # noqa: F401
from eeeyse.data.sources.github.cards import MODULE
from eeeyse.features import workspace

TOOLS = ["compare", "series", "filter", "category_stats"]
MAX_ROWS = 30


class ToolError(DatasetError):
    pass


def dataset(con: sqlite3.Connection, wid: str, day: str | None) -> dict:
    """冻结在 day 的数据集；按任务类型选 GitHub 快照或通用条目。"""
    return _ds.dataset(con, wid, day, github=workspace.data_module(con, wid) == MODULE)


def snapshot_day(con: sqlite3.Connection, wid: str) -> str | None:
    return _ds.snapshot_day(con, wid, github=workspace.data_module(con, wid) == MODULE)


resolve, overview, _fmt = _ds.resolve, _ds.overview, _ds._fmt


# ---------------------------------------------------------------- 工具

def _table(cols, rows, title="") -> dict:
    return {"type": "table", "title": title, "columns": cols, "rows": rows}


def compare(ds: dict, params: dict) -> dict:
    keys, missing = resolve(ds, params.get("keys") or [])
    if len(keys) < 1:
        raise ToolError("compare 需要至少 1 个能在快照里找到的条目" + (f"；没找到：{'、'.join(missing)}" if missing else ""))
    cols = ["条目", ds["metric_label"], "较上期", "增幅", "分类"] + (["语言", "许可证", "创建", "最近推送"] if ds["kind"] == "github" else ["时间", "相关性"])
    rows = []
    for k in keys:
        r = ds["rows"][k]
        base = [r["title"], _fmt(r["metric"]), (f"{r['delta']:+,.0f}" if r["delta"] is not None else "—"),
                (f"{r['growth_pct']}%" if r["growth_pct"] is not None else "—"), r["category_label"] or "—"]
        base += ([r["language"] or "—", r["license"] or "—", r["created_at"] or "—", r["pushed_at"] or "—"] if ds["kind"] == "github"
                 else [r["created_at"] or "—", f"{round((r.get('relevance') or 0) * 100)}%" if r.get("relevance") is not None else "—"])
        rows.append(base)
    summary = "；".join(f"{ds['rows'][k]['title']}: {ds['metric_label']} {_fmt(ds['rows'][k]['metric'])}"
                       + (f"，较上期 {ds['rows'][k]['delta']:+,.0f}" if ds["rows"][k]["delta"] is not None else "") for k in keys)
    return {"blocks": [_table(cols, rows, f"对比（快照 {ds['day']}）")], "summary": summary, "missing": missing}


def series(ds: dict, params: dict) -> dict:
    keys, missing = resolve(ds, params.get("keys") or [])
    if not keys:
        raise ToolError("series 需要至少 1 个能在快照里找到的条目")
    ser = ds["series"](keys)
    days = sorted({d for k in keys for d, _ in ser[k]})
    rows = [[d] + [_fmt(next((v for dd, v in ser[k] if dd == d), None)) for k in keys] for d in days]
    stats = []
    for k in keys:
        pts = ser[k]
        if len(pts) >= 2:
            stats.append({"label": ds["rows"][k]["title"][:40], "value": f"{pts[-1][1] - pts[0][1]:+,.0f}",
                          "hint": f"{pts[0][0][5:]} → {pts[-1][0][5:]}", "tone": "up" if pts[-1][1] >= pts[0][1] else "down"})
    blocks = ([{"type": "stats", "items": stats[:6]}] if stats else []) + [_table(["日期"] + [ds["rows"][k]["title"][:30] for k in keys], rows, f"{ds['metric_label']} 序列")]
    summary = "；".join(f"{ds['rows'][k]['title']}: " + " → ".join(f"{d[5:]} {_fmt(v)}" for d, v in ser[k]) for k in keys)
    return {"blocks": blocks, "summary": summary, "missing": missing}


def filter_(ds: dict, params: dict) -> dict:
    rows = list(ds["rows"].values())
    cat, lang, kw = params.get("category"), params.get("language"), (params.get("keyword") or "").lower().strip()
    if cat:
        cl = str(cat).lower()
        rows = [r for r in rows if (r["category"] or "").lower() == cl or (r["category_label"] or "").lower() == cl]
    if lang:
        rows = [r for r in rows if (r["language"] or "").lower() == str(lang).lower()]
    if params.get("min_metric") is not None:
        rows = [r for r in rows if (r["metric"] or 0) >= float(params["min_metric"])]
    if params.get("min_delta") is not None:
        rows = [r for r in rows if r["delta"] is not None and r["delta"] >= float(params["min_delta"])]
    if params.get("created_after"):
        rows = [r for r in rows if (r["created_at"] or "") >= str(params["created_after"])[:10]]
    if kw:
        rows = [r for r in rows if kw in (r["title"] + " " + r["summary"] + " " + " ".join(r["topics"])).lower()]
    sort = params.get("sort") if params.get("sort") in ("metric", "delta") else "delta"
    rows.sort(key=lambda r: ((r[sort] if r[sort] is not None else -1e18), r["metric"] or 0), reverse=True)
    total = len(rows)
    lim = max(1, min(int(params.get("limit") or 15), MAX_ROWS))
    rows = rows[:lim]
    cols = ["条目", ds["metric_label"], "较上期", "分类"] + (["语言"] if ds["kind"] == "github" else [])
    trs = [[r["title"], _fmt(r["metric"]), (f"{r['delta']:+,.0f}" if r["delta"] is not None else "—"), r["category_label"] or "—"]
           + ([r["language"] or "—"] if ds["kind"] == "github" else []) for r in rows]
    cond = "，".join(f"{k}={v}" for k, v in params.items() if v not in (None, "", []) and k != "limit") or "无条件"
    return {"blocks": [{"type": "stats", "items": [{"label": "符合条件", "value": str(total), "hint": cond[:60]}]},
                       _table(cols, trs, f"筛选结果（前 {len(rows)} 个，按{'总量' if sort == 'metric' else '变化'}排序）")],
            "summary": f"条件 {cond}：共 {total} 个；前几名 " + "、".join(r["title"] for r in rows[:8]), "missing": []}


def category_stats(ds: dict, params: dict) -> dict:
    agg: dict[str, dict] = {}
    for r in ds["rows"].values():
        a = agg.setdefault(r["category_label"] or "未分类", {"n": 0, "delta": 0, "langs": {}})
        a["n"] += 1
        a["delta"] += max(0, r["delta"] or 0)
        if r["language"]:
            a["langs"][r["language"]] = a["langs"].get(r["language"], 0) + 1
    rows = []
    for k, a in sorted(agg.items(), key=lambda x: -x[1]["n"]):
        top = sorted(a["langs"].items(), key=lambda x: -x[1])[:3]
        rows.append([k, str(a["n"]), f"+{a['delta']:,.0f}"] + (["、".join(f"{lang} {c}" for lang, c in top) or "—"] if ds["kind"] == "github" else []))
    cols = ["分类", "条目数", "较上期增量"] + (["主要语言"] if ds["kind"] == "github" else [])
    return {"blocks": [_table(cols, rows, f"分类统计（快照 {ds['day']}）")],
            "summary": "；".join(f"{r[0]} {r[1]} 个，增量 {r[2]}" for r in rows), "missing": []}


RUN = {"compare": compare, "series": series, "filter": filter_, "category_stats": category_stats}


def run(con: sqlite3.Connection, wid: str, day: str | None, tool: str, params: dict | None) -> dict:
    if tool not in RUN:
        raise ToolError(f"没有分析工具 {tool}；可用：{'、'.join(TOOLS)}")
    ds = dataset(con, wid, day)
    res = RUN[tool](ds, params or {})
    res["blocks"] = genui.sanitize(res["blocks"])
    res["day"] = ds["day"]
    return res
