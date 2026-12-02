"""1 号工作任务（GitHub AI / Agent 项目）的完整成果：日报、周报、月报、项目详情。

数据全部来自 eeeyse 数据库里已导入的每日快照（人工规则已应用），以及数据来源目录里只读的
速读卡（summaries.json / summaries.en.json）与 README 摘录（readmes/）。不发网络请求、不写日报项目的文件。
"""
from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from eeeyse.data.sources.github import boards
from eeeyse.data.sources.github.cards import CARD_FIELDS, CAT, MODULE, card, summaries  # noqa: F401
from eeeyse.core import config
from eeeyse.data.sources.github import periods
from eeeyse.data.sources.github import readme

class ReportError(LookupError):
    pass


def _readmes(cfg) -> Path:
    return Path(cfg.summaries_dir) / "readmes"


def _cards(cfg, names) -> dict:
    out = {}
    for n in dict.fromkeys(names):
        out[n] = {"card": card(cfg, n), "readme": readme.has(_readmes(cfg), n)}
    return out


def _series(con: sqlite3.Connection, names: list[str]) -> dict[str, list]:
    """榜单上出现的项目的星数序列（列表行里的迷你折线用）。"""
    out: dict[str, list] = {n: [] for n in names}
    if not names:
        return out
    q = ",".join("?" * len(names))
    for x in con.execute(f"SELECT r.full_name, s.day, st.stars FROM repo_stat st JOIN repo r ON r.id = st.repo_id "
                         f"JOIN snapshot s ON s.id = st.snapshot_id WHERE s.module=? AND r.full_name IN ({q}) ORDER BY s.day",
                         [MODULE] + names):
        out[x["full_name"]].append([x["day"], x["stars"]])
    return out


def _names(rows_lists) -> list[str]:
    out = []
    for rows in rows_lists:
        out += [r["full_name"] for r in rows]
    return out


def days(con: sqlite3.Connection) -> list[str]:
    return [r["day"] for r in con.execute("SELECT day FROM snapshot WHERE module=? ORDER BY day", (MODULE,))]


def _fmt(n) -> str:
    n = float(n)
    if abs(n) >= 1e6:
        return f"{n / 1e6:.1f}M"
    if abs(n) >= 1e4:
        return f"{n / 1e3:.1f}k"
    return f"{n:,.0f}"


def _daily_context(con: sqlite3.Connection, day: str) -> dict:
    """原日报 daily_context 的对应：名次变化、各类增星合计、语言分布、期数。"""
    snaps = [s for s in periods.snapshots_from_db(con, MODULE) if s["date"] <= day]
    ctx = {"issue": len(snaps), "data_start": snaps[0]["date"] if snaps else day,
           "old_all": None, "old_cat": {}, "cat_delta": None, "langs": [], "pool": 0}
    if not snaps:
        return ctx
    cur = periods._clean(snaps[-1], set(), {})
    ctx["langs"], ctx["pool"] = periods.languages(cur), len(cur)
    if len(snaps) >= 2:
        old = periods._clean(snaps[-2], set(), {})
        ctx["old_all"] = periods._ranks(old)
        ctx["old_cat"] = {k: periods._ranks(old, k) for k in periods.CAT_ORDER}
        cd = {k: 0 for k in periods.CAT_ORDER}
        for n, r in cur.items():
            if n in old:
                cd[r["category"]] = cd.get(r["category"], 0) + max(0, r["stars"] - old[n]["stars"])
        ctx["cat_delta"] = cd
    return ctx


def daily_observations(d: dict) -> list[dict]:
    """今日观察（口径同原日报）：头部集中度、语言分布、新项目窗口、留意。"""
    top = d["top"]
    total = sum(r["stars"] for r in top) or 1
    head = sum(r["stars"] for r in top[:3])
    langs: dict[str, int] = {}
    for r in top:
        k = r.get("language") or "其他"
        langs[k] = langs.get(k, 0) + 1
    items = [{"label": "头部集中度", "text": f"Top 10 合计 {_fmt(total)} ★，前三名占 {100 * head / total:.0f}%。"},
             {"label": "语言分布", "text": "、".join(f"{k} {v}" for k, v in sorted(langs.items(), key=lambda x: -x[1])) + "。"}]
    if d["growth_mode"] != "snapshot_delta" and d["growth"]:
        g0 = d["growth"][0]
        n = sum(1 for g in d["growth"] if any(k in ((g.get("description") or "") + " " + g["full_name"]).lower() for k in ("agent", "skill", "mcp")))
        items.append({"label": "新项目窗口", "text": f"近 {d['window_days']} 天新建项目中最快的是 {g0['full_name']}（{(g0.get('stars_per_day') or 0):.0f} ★/天）。"
                                                   f"榜内 {len(d['growth'])} 个项目里有 {n} 个是 Agent 技能 / MCP 插件形态。"})
    if d.get("cat_delta"):
        cd = d["cat_delta"]
        cs = sum(cd.values()) or 1
        lead = max(cd, key=cd.get)
        items.append({"label": "分类动量", "text": "，".join(f"{CAT[c]} {100 * cd[c] / cs:.0f}%" for c in periods.CAT_ORDER)
                      + f"。今天的增星主要来自「{CAT[lead]}」。"})
    items.append({"label": "留意", "text": "Star 是传播指标而非质量指标；榜单用于发现，选型仍需看 issue 响应、发版节奏与许可证。"})
    return items


METHOD_DAILY = [
    {"label": "数据来源", "text": "1 号任务的数据来自 GitHub AI 日报项目每天 09:30 的快照，只读导入 eeeyse 数据库；人工规则（排除、分类修正）已应用。"},
    {"label": "增量", "text": "增长 = 本次快照 − 上一份快照的星数；只有一份快照时退化为近期新建项目的日均增星。"},
    {"label": "分类", "text": "按「主业务」分三类：模型 / 训练 / 推理 → 模型领域；Agent 框架、MCP、技能、RAG → Agent / 工具；AI 只是增强项的平台、内容工具、教程清单 → AI 相关。"},
    {"label": "速读卡", "text": "由 README 摘录提炼，数字都能在 README 里找到原文；没有 README 摘录的项目显示「速读待补」与原始描述。"},
    {"label": "专家日评", "text": "由本任务的主责专家每天撰写，每条判断附依据；数字以快照为准。"},
    {"label": "局限", "text": "Star 反映传播而非质量；单日增量受发版、上热搜影响大，更长周期看周报 / 月报。"},
]


def daily(con: sqlite3.Connection, day: str | None = None) -> dict:
    cfg = config.load()
    try:
        d = boards.daily(con, cfg, day=day, module=MODULE)
    except LookupError as e:
        raise ReportError(str(e)) from None
    ctx = _daily_context(con, d["date"])
    if ctx["old_all"] is not None:                       # 名次变化（相对上一份快照）
        periods._moves(d["top"], ctx["old_all"], True)
        for k, c in d["categories"].items():
            periods._moves(c["top"], ctx["old_cat"].get(k) or {}, True)
    lists = [d["top"], d["growth"]] + [c["top"] + c["growth"] for c in d["categories"].values()]
    d["days"] = days(con)
    i = d["days"].index(d["date"])
    d["prev_day"] = d["days"][i - 1] if i > 0 else None
    d["next_day"] = d["days"][i + 1] if i + 1 < len(d["days"]) else None
    d["cards"] = _cards(cfg, _names(lists))
    d["series"] = _series(con, list(d["cards"]))
    d["category_labels"] = CAT
    d.update(issue=ctx["issue"], data_start=ctx["data_start"], languages=ctx["langs"], pool=ctx["pool"],
             cat_delta=ctx["cat_delta"], has_moves=ctx["old_all"] is not None,
             briefs=sum(1 for c in d["cards"].values() if c["card"]))
    d["observations"] = daily_observations(d)
    d["method"] = METHOD_DAILY
    return d


def period_index(con: sqlite3.Connection) -> dict:
    snaps = periods.snapshots_from_db(con, MODULE)
    if not snaps:
        raise ReportError("没有快照")
    out = {}
    latest = periods.sdate(snaps[-1])
    for kind in ("week", "month"):
        items = []
        prev = periods.bounds(kind, periods.previous_period(kind, snaps))[2]
        for d in periods.periods_to_build(kind, snaps):
            p = periods.compute_period(kind, d, snaps)
            if p is None:
                continue
            start, end = date.fromisoformat(p["start"]), date.fromisoformat(p["end"])
            items.append({"key": f"{kind}-{p['label']}", "kind": kind, "label": p["label"], "start": p["start"], "end": p["end"],
                          "status": p["status"], "final": p["final"], "current": start <= latest <= end,
                          "default": p["label"] == prev})
        out[kind] = items
    return out


def period(con: sqlite3.Connection, key: str) -> dict:
    try:
        kind, label = key.split("-", 1)
    except ValueError:
        raise ReportError("期号格式应为 week-2026-W48 或 month-2026-11") from None
    if kind not in ("week", "month"):
        raise ReportError("期号格式应为 week-… 或 month-…")
    snaps = periods.snapshots_from_db(con, MODULE)
    for d in periods.periods_to_build(kind, snaps):
        if periods.bounds(kind, d)[2] == label:
            p = periods.compute_period(kind, d, snaps)
            lists = [p["top"], p["growth"], p["newcomers"]] + [c["top"] + c["growth"] for c in p["categories"].values()]
            p["cards"] = _cards(config.load(), _names(lists))
            p["category_labels"] = CAT
            p["key"] = key
            p["briefs"] = sum(1 for c in p["cards"].values() if c["card"])
            p["first_full"] = _first_full(snaps, kind)
            p["observations"] = period_observations(p)
            p["method"] = period_method(p)
            return p
    raise ReportError(f"没有 {key} 这一期")


def _first_full(snaps: list[dict], kind: str) -> str | None:
    for d in periods.periods_to_build(kind, snaps):
        p = periods.compute_period(kind, d, snaps)
        if p and p["status"] == "ok" and not p["partial"]:
            return p["label"]
    return None


def period_observations(p: dict) -> list[dict]:
    """周 / 月观察（口径同原日报 build_period.observations）。"""
    T = "本周" if p["kind"] == "week" else "本月"
    items = []
    g = p["growth"]
    if p["status"] == "ok" and g:
        g0 = g[0]
        items.append({"label": "最大赢家", "text": f"{T}增星最多的是 {g0['full_name']}：+{g0['delta']:,} ★（日均 +{_fmt(g0.get('per_day') or 0)}，增幅 {g0.get('growth_pct', 0):.1f}%）。"})
        total = p["total_delta"] or 1
        top10 = sum(r["delta"] for r in g)
        items.append({"label": "集中度", "text": f"增长前 10 合计 +{_fmt(top10)} ★，占候选池{T}增星总量（+{_fmt(total)}）的 {100 * top10 / total:.0f}%。"})
        cd = {c: p["categories"][c]["delta_sum"] for c in periods.CAT_ORDER}
        cs = sum(cd.values()) or 1
        lead = max(cd, key=cd.get)
        items.append({"label": "分类动量", "text": "，".join(f"{CAT[c]} {100 * cd[c] / cs:.0f}%" for c in periods.CAT_ORDER) + f"。{T}增量主要来自「{CAT[lead]}」。"})
        sk = sorted(((v, n) for n, v in p["streak"].items() if v >= 2), reverse=True)
        if sk and p["daily_pairs"] >= 2:
            items.append({"label": "持续性", "text": f"{len(sk)} 个项目在 {p['daily_pairs']} 次日榜里至少两次进入前 10，最稳的是 {sk[0][1]}（×{sk[0][0]}）。"})
        new_top = [r["full_name"] for r in p["top"] if r.get("move") == "new"]
        if new_top:
            items.append({"label": "头部变动", "text": f"新进总榜前 10：{'、'.join(new_top)}。"})
    nw = p["newcomers"]
    if nw:
        n0 = nw[0]
        cats: dict[str, int] = {}
        for r in nw:
            cats[r["category"]] = cats.get(r["category"], 0) + 1
        lead = max(cats, key=cats.get)
        items.append({"label": "新星", "text": f"{T}新建且进入候选池的 AI 仓库有 {p['newcomers_total']} 个，Star 最多的是 {n0['full_name']}"
                                              f"（{_fmt(n0['stars'])} ★，上线 {round(n0['age_days'])} 天）。前 {len(nw)} 名里 {cats[lead]} 个属于「{CAT[lead]}」。"})
    if p["status"] != "ok":
        items.append({"label": "数据", "text": f"{T}暂无增量；增长、名次升降、日榜上榜次数都要有期初和期末两份快照才有。"
                                              + (f"第一份完整的是 {p['first_full']}。" if p.get("first_full") else "")})
    items.append({"label": "留意", "text": "Star 是传播指标而非质量指标；周 / 月榜能过滤单日噪声，但发版日、上热搜仍会造成脉冲。"})
    return items


def period_method(p: dict) -> list[dict]:
    span = "ISO 周（周一 ~ 周日）" if p["kind"] == "week" else "自然月"
    return [
        {"label": "周期", "text": f"{span}；期末 = 期内最新一份快照，期未结束时就是「截至今日」。"},
        {"label": "基线", "text": f"期初前最后一份快照（离期初不超过 {periods.BASELINE_SLACK_DAYS} 天）；找不到时用期内第一份快照，并标注。"},
        {"label": "增长", "text": "期末 − 基线的星数；日均 = 增长 ÷ 覆盖天数。"},
        {"label": "日榜", "text": "期内相邻两份快照做差、取前 10，统计每个项目进入前 10 的次数。"},
        {"label": "新星", "text": "期内创建的仓库（候选池与新建池），按 Star 排序。"},
        {"label": "数据来源", "text": "GitHub AI 日报项目的每日快照，只读导入 eeeyse；与原日报口径一致。"},
    ]


def repo(con: sqlite3.Connection, name: str) -> dict:
    cfg = config.load()
    r = con.execute("SELECT * FROM repo WHERE full_name=?", (name,)).fetchone()
    if r is None:
        raise ReportError(f"没有仓库 {name}")
    series = [dict(x) for x in con.execute(
        "SELECT s.day, st.stars, COALESCE(rule.category, st.category) AS category FROM repo_stat st "
        "JOIN snapshot s ON s.id = st.snapshot_id LEFT JOIN repo_rule rule ON rule.full_name = ? "
        "WHERE st.repo_id=? AND s.module=? ORDER BY s.day", (name, r["id"], MODULE))]
    topics = [t[0] for t in con.execute("SELECT topic FROM repo_topic WHERE repo_id=? ORDER BY topic", (r["id"],))]
    en = summaries(cfg, "en").get(name)
    last = con.execute("SELECT st.stars, st.forks, st.pushed_at, st.age_days, st.stars_per_day, s.day FROM repo_stat st "
                       "JOIN snapshot s ON s.id = st.snapshot_id WHERE st.repo_id=? AND s.module=? ORDER BY s.day DESC LIMIT 1",
                       (r["id"], MODULE)).fetchone()
    latest = dict(last) if last else {}
    if len(series) >= 2:
        prev, cur = series[-2]["stars"], series[-1]["stars"]
        latest["delta"] = cur - prev
        latest["growth_pct"] = round(100 * (cur - prev) / prev, 2) if prev else None
        latest["baseline_day"] = series[-2]["day"]
    return {"name": name, "url": r["url"], "description": r["description"], "language": r["language"],
            "license": r["license"], "homepage": r["homepage"], "created_at": r["created_at"], "topics": topics,
            "series": series, "latest": latest, "category": series[-1]["category"] if series else None,
            "category_label": CAT.get(series[-1]["category"]) if series else None, "card": card(cfg, name),
            "card_en": {k: en.get(k) for k in CARD_FIELDS if en.get(k)} if isinstance(en, dict) else None,
            "readme": readme.load(_readmes(cfg), name)}
