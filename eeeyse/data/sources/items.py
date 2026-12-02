"""通用数据层（L2）：工作任务自动构建后交付的条目、指标、速读卡与模块定义的只读查询。

写入由数据接入（批次入库）和自动构建（模块定义、分类、速读卡）负责；这里只读。
"""
from __future__ import annotations

import json
import sqlite3

from eeeyse.data.sources.github import readme

FOCUS_N = 10


class ItemsError(RuntimeError):
    pass


# ---------------------------------------------------------------- 模块定义

def current(con: sqlite3.Connection, wid: str) -> dict | None:
    r = con.execute("SELECT * FROM module_def WHERE workspace_id=? AND status IN ('valid', 'active') "
                    "ORDER BY version DESC LIMIT 1", (wid,)).fetchone()
    if not r:
        return None
    return {"id": r["id"], "version": r["version"], "kind": r["kind"], "status": r["status"], "created_at": r["created_at"],
            "spec": json.loads(r["spec"]), "meta": json.loads(r["meta"]) if r["meta"] else {}}


def by_id(con: sqlite3.Connection, mid: str) -> dict | None:
    r = con.execute("SELECT * FROM module_def WHERE id=?", (mid,)).fetchone()
    return {"id": r["id"], "workspace_id": r["workspace_id"], "kind": r["kind"], "status": r["status"],
            "spec": json.loads(r["spec"])} if r else None


# ---------------------------------------------------------------- 条目

def module_of(con: sqlite3.Connection, wid: str) -> dict | None:
    return current(con, wid)


def periods(con: sqlite3.Connection, mid: str) -> list[str]:
    return [r[0] for r in con.execute("SELECT DISTINCT period FROM batch WHERE module_id=? AND status='accepted' ORDER BY period", (mid,))]


def latest_period(con: sqlite3.Connection, wid: str) -> str | None:
    m = module_of(con, wid)
    p = periods(con, m["id"]) if m else []
    return p[-1] if p else None


def _items(con, mid: str, period: str) -> list[dict]:
    out = []
    for r in con.execute("SELECT * FROM item WHERE module_id=? AND last_seen=? ORDER BY id", (mid, period)):
        d = dict(r)
        d["fields"] = json.loads(d["fields"])
        d["new"] = d["first_seen"] == period
        out.append(d)
    return out


def _metrics(con, ids: list[int], period: str, prev: str | None) -> dict[int, dict]:
    out: dict[int, dict] = {i: {} for i in ids}
    if not ids:
        return out
    q = ",".join("?" * len(ids))
    for r in con.execute(f"SELECT item_id, metric, value FROM item_metric WHERE period=? AND item_id IN ({q})", [period] + ids):
        out[r["item_id"]].setdefault(r["metric"], {})["value"] = r["value"]
    if prev:
        for r in con.execute(f"SELECT item_id, metric, value FROM item_metric WHERE period=? AND item_id IN ({q})", [prev] + ids):
            m = out[r["item_id"]].setdefault(r["metric"], {})
            m["prev"] = r["value"]
    for d in out.values():
        for m in d.values():
            if "value" in m and "prev" in m:
                m["delta"] = m["value"] - m["prev"]
    return out


def _cards(con, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    q = ",".join("?" * len(ids))
    return {r["item_id"]: {"card": json.loads(r["card"]), "status": r["status"], "review": json.loads(r["review"] or "null")}
            for r in con.execute(f"SELECT * FROM item_card WHERE lang='zh' AND item_id IN ({q})", ids)}


def snapshot(con: sqlite3.Connection, wid: str, period: str | None = None) -> dict:
    """某一期的条目、指标、卡片与重点条目（成果页、提示词共用）。"""
    m = module_of(con, wid)
    if m is None:
        raise ItemsError("任务还没有模块定义")
    ps = periods(con, m["id"])
    if not ps:
        raise ItemsError("还没有通过校验的数据")
    period = period or ps[-1]
    if period not in ps:
        raise ItemsError(f"没有 {period} 这一期")
    prev = next((p for p in reversed(ps) if p < period), None)
    s = m["spec"]
    items = _items(con, m["id"], period)
    ids = [i["id"] for i in items]
    mets = _metrics(con, ids, period, prev)
    cards = _cards(con, ids)
    primary = s["metrics"][0]["name"] if s["metrics"] else None
    for it in items:
        it["metrics"] = mets.get(it["id"], {})
        c = cards.get(it["id"])
        it["card"] = c["card"] if c and c["status"] == "approved" else None
        it["card_status"] = c["status"] if c else None
    if s["kind"] == "ranked" and primary:
        def growth(it):
            mm = it["metrics"].get(primary, {})
            return (mm.get("delta") if mm.get("delta") is not None else -1e18, mm.get("value") or 0)
        focus = sorted(items, key=growth, reverse=True)[:FOCUS_N]
    else:
        focus = sorted([i for i in items if i["new"]] or items,
                       key=lambda i: (i["relevance"] if i["relevance"] is not None else -1, i["time"] or ""), reverse=True)[:FOCUS_N]
    return {"module": m, "period": period, "prev": prev, "periods": ps, "items": items, "focus": [i["id"] for i in focus],
            "primary": primary}


def line(it: dict, s: dict, cats: dict) -> str:
    parts = [it["key"], it["title"][:120], cats.get(it["category"], it["category"] or "未分类")]
    for name, mm in it["metrics"].items():
        if "value" in mm:
            parts.append(f"{name}={mm['value']:g}" + (f"（较上期 {mm['delta']:+g}）" if mm.get("delta") is not None else ""))
    if it["time"]:
        parts.append(str(it["time"])[:10])
    if it["new"]:
        parts.append("本期新增")
    line = " | ".join(parts)
    if it["summary"]:
        line += f"\n  摘要：{it['summary'][:240]}"
    if it.get("card"):
        line += f"\n  速读卡：{it['card'].get('tagline', '')}"
    return line


def data_context(con: sqlite3.Connection, wid: str, n: int = 12) -> str:
    """给主管 / 分析 / 编辑 / 专家看的当期数据（只用已交付的数据）。"""
    try:
        snap = snapshot(con, wid)
    except ItemsError as e:
        return f"<data_context>\n{e}\n</data_context>"
    s = snap["module"]["spec"]
    cats = {c["id"]: c["label"] for c in s["categories"]}
    by_id = {i["id"]: i for i in snap["items"]}
    focus = [by_id[i] for i in snap["focus"]][:n]
    counts = {}
    for it in snap["items"]:
        counts[cats.get(it["category"], "未分类")] = counts.get(cats.get(it["category"], "未分类"), 0) + 1
    head = (f"Module: {s['name']} ({'ranked' if s['kind'] == 'ranked' else 'stream'}; entity: {s['entity']['name']}). "
            f"Period {snap['period']}" + (f", previous period {snap['prev']}" if snap["prev"] else ", first period") +
            f". {len(snap['items'])} items this period, {sum(1 for i in snap['items'] if i['new'])} new. "
            "By category: " + "，".join(f"{k} {v}" for k, v in counts.items()) + ".")
    return ("<data_context>\n" + head + "\nKey items (identifier | title | category | metrics | date):\n"
            + "\n".join("- " + line(i, s, cats) for i in focus) + "\n</data_context>")


# ---------------------------------------------------------------- 步骤


# ---------------------------------------------------------------- 成果页

def feed(con: sqlite3.Connection, wid: str, period: str | None = None) -> dict:
    snap = snapshot(con, wid, period)
    s = snap["module"]["spec"]
    cats = {c["id"]: c["label"] for c in s["categories"]}
    view = [{"id": i["id"], "key": i["key"], "title": i["title"], "url": i["url"], "summary": (i["summary"] or "")[:300],
             "time": i["time"], "category": i["category"], "category_label": cats.get(i["category"], "未分类" if i["category"] != "other" else "其他"),
             "relevance": i["relevance"], "new": i["new"], "metrics": i["metrics"], "card": i["card"],
             "focus": i["id"] in snap["focus"]} for i in snap["items"]]
    by_id = {v["id"]: v for v in view}
    if snap["primary"] and view:                    # 主指标序列（列表行的迷你折线）
        q = ",".join("?" * len(view))
        for x in con.execute(f"SELECT item_id, period, value FROM item_metric WHERE metric=? AND item_id IN ({q}) ORDER BY period",
                             [snap["primary"]] + [v["id"] for v in view]):
            by_id[x["item_id"]].setdefault("spark", []).append([x["period"], x["value"]])
    timeline = [{"period": r["period"], "items": r["items"]} for r in con.execute(
        "SELECT period, sum(items) AS items FROM batch WHERE module_id=? AND status='accepted' GROUP BY period ORDER BY period DESC LIMIT 14",
        (snap["module"]["id"],))]
    groups = []
    for c in s["categories"] + [{"id": "other", "label": "其他"}]:
        rows = [v for v in view if v["category"] == c["id"]]
        if rows:
            groups.append({"id": c["id"], "label": c["label"], "count": len(rows)})
    return {"kind": s["kind"], "name": s["name"], "entity": s["entity"]["name"], "period": snap["period"], "prev": snap["prev"],
            "periods": snap["periods"], "primary": snap["primary"], "metrics": s["metrics"], "categories": groups,
            "focus": [by_id[i] for i in snap["focus"]], "items": view, "timeline": list(reversed(timeline)),
            "cards": sum(1 for v in view if v["card"])}


def item_detail(con: sqlite3.Connection, wid: str, key: str) -> dict:
    m = module_of(con, wid)
    if m is None:
        raise ItemsError("任务还没有模块定义")
    r = con.execute("SELECT * FROM item WHERE module_id=? AND key=?", (m["id"], key)).fetchone()
    if r is None:                                   # 主管编排的卡片只有标题 / 链接：按链接、标题再找一次
        r = con.execute("SELECT * FROM item WHERE module_id=? AND (url=? OR title=?) ORDER BY last_seen DESC LIMIT 1",
                        (m["id"], key, key)).fetchone()
    if r is None:
        raise ItemsError("没有这个条目")
    series = {}
    for x in con.execute("SELECT period, metric, value FROM item_metric WHERE item_id=? ORDER BY period", (r["id"],)):
        series.setdefault(x["metric"], []).append([x["period"], x["value"]])
    atts = [{"name": a["name"], "html": readme.render_md(a["content"][:20000], "_/_"), "truncated": bool(a["truncated"]),
             "chars": len(a["content"])} for a in con.execute("SELECT * FROM item_attachment WHERE item_id=? ORDER BY name", (r["id"],))]
    c = con.execute("SELECT * FROM item_card WHERE item_id=? AND lang='zh'", (r["id"],)).fetchone()
    labels = {a["name"]: a["label"] for a in m["spec"]["attachments"]}
    for a in atts:
        a["label"] = labels.get(a["name"], a["name"])
    return {"key": r["key"], "title": r["title"], "url": r["url"], "summary": r["summary"], "time": r["time"],
            "category": r["category"], "relevance": r["relevance"], "fields": json.loads(r["fields"]), "first_seen": r["first_seen"],
            "last_seen": r["last_seen"], "series": series, "attachments": atts,
            "card": json.loads(c["card"]) if c else None, "card_status": c["status"] if c else None,
            "card_review": json.loads(c["review"] or "null") if c else None}
