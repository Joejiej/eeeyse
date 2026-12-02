"""周 / 月维度的榜单（移植自 GitHub AI 日报的 periods.py，口径一致）。

口径
- 周 = ISO 周（周一 ~ 周日），月 = 自然月。
- 基线 = 本期开始前最后一份快照（离期初不超过 BASELINE_SLACK_DAYS 天）；找不到时退回期内第一份快照，并标记 partial。
- 期末 = 期内最新一份快照；期未结束时就是「截至今日」。
- 期内只有一份快照时无法做差，status = accumulating；期内没有快照、只能用期后快照参考时 status = no_data。

数据来自 eeeyse 数据库（已导入的每日快照，人工规则已应用），不读写日报项目的文件。
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

CAT_ORDER = ["model", "agent", "semi"]
BASELINE_SLACK_DAYS = 2
TOP_N = 10
CAT_GROWTH_N = 5


def snapshots_from_db(con: sqlite3.Connection, module: str = "github-ai") -> list[dict]:
    """把数据库里的快照还原成日报项目的快照格式（repos = 候选池，fresh = 新建仓库）；被人工规则排除的不出现。"""
    out = []
    for s in con.execute("SELECT id, day, captured_at, universe_size FROM snapshot WHERE module=? ORDER BY day", (module,)):
        snap = {"date": s["day"], "captured_at": s["captured_at"], "universe_size": s["universe_size"], "repos": [], "fresh": []}
        for r in con.execute("""
            SELECT r.full_name, r.url, r.description, r.language, r.license, r.homepage, r.created_at,
                   st.stars, st.forks, st.pushed_at, st.in_pool,
                   COALESCE(rule.category, st.category) AS category,
                   (SELECT group_concat(topic, ',') FROM repo_topic t WHERE t.repo_id = r.id) AS topics
            FROM repo_stat st JOIN repo r ON r.id = st.repo_id
            LEFT JOIN repo_rule rule ON rule.full_name = r.full_name
            WHERE st.snapshot_id = ? AND COALESCE(rule.exclude, 0) = 0""", (s["id"],)):
            d = dict(r)
            d["topics"] = d["topics"].split(",") if d["topics"] else []
            (snap["repos"] if d.pop("in_pool") else snap["fresh"]).append(d)
        out.append(snap)
    return out


def sdate(s: dict) -> date:
    return date.fromisoformat(s["date"])


def captured(s: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(s["captured_at"])
    except (KeyError, ValueError):
        return None


# ---------------------------------------------------------------- 周期

def bounds(kind: str, d: date) -> tuple[date, date, str]:
    if kind == "week":
        start = d - timedelta(days=d.weekday())
        end = start + timedelta(days=6)
        y, w, _ = d.isocalendar()
        return start, end, f"{y}-W{w:02d}"
    if kind == "month":
        start = d.replace(day=1)
        nxt = (start + timedelta(days=32)).replace(day=1)
        return start, nxt - timedelta(days=1), f"{d.year}-{d.month:02d}"
    raise ValueError(kind)


def shift(kind: str, d: date, n: int) -> date:
    """把日期挪到前 / 后 n 个周期（返回该周期的第一天）。"""
    start = bounds(kind, d)[0]
    for _ in range(abs(n)):
        if n < 0:
            start = bounds(kind, start - timedelta(days=1))[0]
        else:
            start = bounds(kind, start)[1] + timedelta(days=1)
    return start


def periods_to_build(kind: str, snaps: list[dict]) -> list[date]:
    """从「第一份快照的上一个周期」到「最新快照所在周期」，每个周期返回第一天。

    多往前一个周期，是为了让周报 / 月报一上线就能看「上周 / 上月」，而不是从今天才开始。
    """
    if not snaps:
        return []
    cur = shift(kind, sdate(snaps[0]), -1)
    last = bounds(kind, sdate(snaps[-1]))[0]
    out = []
    while cur <= last:
        out.append(cur)
        cur = shift(kind, cur, 1)
    return out


def previous_period(kind: str, snaps: list[dict]) -> date:
    """周报 / 月报默认展示的那一期：最新快照所在周期的上一个（已结束的完整周期）。"""
    return shift(kind, sdate(snaps[-1]), -1)


def all_periods(kind: str, snaps: list[dict]) -> list[date]:
    """每个有快照的周期取一个代表日期（期内最后一份快照的日期）。"""
    seen: dict[str, date] = {}
    for s in snaps:
        d = sdate(s)
        seen[bounds(kind, d)[2]] = d
    return [seen[k] for k in sorted(seen)]


# ---------------------------------------------------------------- 计算

def _clean(snap: dict, skip: set, overrides: dict, field: str = "repos") -> dict[str, dict]:
    out = {}
    for r in snap.get(field) or []:
        name = r["full_name"]
        if name in skip:
            continue
        r = dict(r)
        if name in overrides:
            r["category"] = overrides[name]
        r["category"] = r.get("category") or "semi"
        out[name] = r
    return out


def languages(repos: dict[str, dict]) -> list:
    c: dict[str, int] = {}
    for r in repos.values():
        k = r.get("language") or "Other"
        c[k] = c.get(k, 0) + 1
    return sorted(c.items(), key=lambda x: -x[1])


def _ranks(repos: dict[str, dict], cat: str | None = None) -> dict[str, int]:
    pool = [r for r in repos.values() if cat is None or r.get("category") == cat]
    pool.sort(key=lambda x: -x["stars"])
    return {r["full_name"]: i + 1 for i, r in enumerate(pool)}


def _moves(rows: list[dict], before: dict[str, int], had_base: bool) -> None:
    for r in rows:
        if not had_base:
            r["move"] = None
        elif r["full_name"] not in before:
            r["move"] = "new"
        else:
            r["move"] = before[r["full_name"]] - r["rank"]


def compute_period(kind: str, d: date, snaps: list[dict], cfg: dict | None = None) -> dict | None:
    """与日报项目 periods.compute_period 口径一致。cfg 为日报项目的人工规则格式；
    从 eeeyse 数据库读出的快照已应用规则，传 None 即可。"""
    cfg = cfg or {}
    skip = set((cfg.get("exclude") or {}).keys())
    overrides = cfg.get("category_overrides") or {}

    start, end, label = bounds(kind, d)
    inside = [s for s in snaps if start <= sdate(s) <= end]
    after = [s for s in snaps if sdate(s) > end]
    before = [s for s in snaps
              if sdate(s) < start and (start - sdate(s)).days <= BASELINE_SLACK_DAYS]
    if inside:
        last = inside[-1]
        base = before[-1] if before else inside[0]
        seq = ([base] if before else []) + inside
    elif after:
        # 期内一份快照都没有（典型：数据从本期之后才开始）。
        # 用期后最近一份快照当「参考」：能看期内新建了什么、现在的格局，但算不出期内增量。
        last = after[0]
        base = before[-1] if before else last
        seq = [base, last] if before else [last]
    else:
        return None
    proxy = not inside
    has_delta = base is not last
    partial = not before

    cur = _clean(last, skip, overrides)
    old = _clean(base, skip, overrides)

    t0, t1 = captured(base), captured(last)
    span_hours = round((t1 - t0).total_seconds() / 3600, 1) if (t0 and t1 and has_delta) else 0.0
    span_days = span_hours / 24 if span_hours else 0.0

    # 增长
    growth_pool = []
    if has_delta:
        for name, r in cur.items():
            if name in old:
                r["delta"] = r["stars"] - old[name]["stars"]
                prev = old[name]["stars"]
                r["growth_pct"] = round(100 * r["delta"] / prev, 2) if prev else 0.0
                r["per_day"] = round(r["delta"] / span_days, 1) if span_days else None
                growth_pool.append(r)
    growth_pool.sort(key=lambda x: -x["delta"])
    growth = [dict(r, rank=i + 1) for i, r in enumerate([g for g in growth_pool if g["delta"] > 0][:TOP_N])]

    # 每日榜上榜次数（相邻两份快照做差，取前 10）
    streak: dict[str, int] = {}
    for a, b in zip(seq, seq[1:], strict=False):
        ca, cb = _clean(a, skip, overrides), _clean(b, skip, overrides)
        deltas = sorted(((cb[n]["stars"] - ca[n]["stars"], n) for n in cb if n in ca), reverse=True)
        for dv, n in deltas[:TOP_N]:
            if dv > 0:
                streak[n] = streak.get(n, 0) + 1
    daily_pairs = max(0, len(seq) - 1)

    # 总榜（带名次变化）
    top = [dict(r, rank=i + 1) for i, r in enumerate(sorted(cur.values(), key=lambda x: -x["stars"])[:TOP_N])]
    _moves(top, _ranks(old), has_delta)

    # 本期新星：期内创建的仓库，全部 Star 都是本期获得
    latest_seen: dict[str, dict] = {}
    for s in (inside or [last]):
        for field in ("repos", "fresh"):
            for name, r in _clean(s, skip, overrides, field).items():
                latest_seen[name] = r
    ref = t1 or datetime.combine(sdate(last), datetime.min.time())
    newcomers = []
    for r in latest_seen.values():
        created = (r.get("created_at") or "")[:10]
        if not created or created < start.isoformat() or created > end.isoformat():
            continue
        try:
            c = datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
            age = max(1.0, (ref - c).total_seconds() / 86400) if ref.tzinfo else 1.0
        except ValueError:
            age = 1.0
        r = dict(r)
        r["age_days"] = round(age, 1)
        r["stars_per_day"] = round(r["stars"] / age, 1)
        newcomers.append(r)
    newcomers.sort(key=lambda x: -x["stars"])
    newcomers_total = len(newcomers)
    newcomers = [dict(r, rank=i + 1) for i, r in enumerate(newcomers[:TOP_N])]

    # 分类
    cats = {}
    cat_delta = {}
    for key in CAT_ORDER:
        pool = [r for r in cur.values() if r.get("category") == key]
        rows = [dict(r, rank=i + 1) for i, r in enumerate(sorted(pool, key=lambda x: -x["stars"])[:TOP_N])]
        _moves(rows, _ranks(old, key), has_delta)
        grow = sorted([r for r in pool if r.get("delta") is not None and r["delta"] > 0],
                      key=lambda x: -x["delta"])
        cat_delta[key] = sum(max(0, r.get("delta") or 0) for r in pool)
        cats[key] = {
            "count": len(pool),
            "top": rows,
            "growth": [dict(r, rank=i + 1) for i, r in enumerate(grow[:CAT_GROWTH_N])],
            "delta_sum": cat_delta[key],
        }

    # 星数序列（只给要展示的项目，供迷你折线用）
    shown = {r["full_name"] for r in top + growth + newcomers}
    for c in cats.values():
        shown |= {r["full_name"] for r in c["top"] + c["growth"]}
    series: dict[str, list] = {n: [] for n in shown}
    for s in seq:
        for r in s.get("repos") or []:
            if r["full_name"] in series:
                series[r["full_name"]].append([s["date"], r["stars"]])

    # 覆盖情况
    data_start = sdate(snaps[0])
    eff_start = max(start, data_start)
    upto = min(end, sdate(last))
    have = {s["date"] for s in inside}
    missing = []
    day = eff_start
    while day <= upto:
        if day.isoformat() not in have:
            missing.append(day.isoformat())
        day += timedelta(days=1)
    latest = sdate(snaps[-1])
    calendar = []
    day = start
    while day <= end:
        iso = day.isoformat()
        if iso in have:
            st = "snap"
        elif day < data_start:
            st = "pre"
        elif day > latest:
            st = "future"
        else:
            st = "miss"
        if base is not last and iso == base["date"]:
            st += " base"
        calendar.append([iso, st])
        day += timedelta(days=1)

    total_delta = sum(max(0, r["delta"]) for r in growth_pool)
    return {
        "kind": kind,
        "label": label,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "date": last["date"],
        "captured_at": last["captured_at"],
        "universe_size": len(cur),
        "languages": languages(cur),
        "status": "ok" if has_delta else ("no_data" if proxy else "accumulating"),
        "proxy": proxy,
        "proxy_gap": (sdate(last) - end).days if proxy else 0,
        "calendar": calendar,
        "final": sdate(last) >= end,
        "partial": partial,
        "baseline_date": base["date"] if has_delta else None,
        "baseline_at": base["captured_at"][:16].replace("T", " ") if has_delta else None,
        "span_hours": span_hours,
        "days_total": (end - start).days + 1,
        "days_elapsed": (upto - start).days + 1,
        "days_covered": len(inside),
        "data_start": data_start.isoformat(),
        "missing_days": missing,
        "daily_pairs": daily_pairs,
        "total_delta": total_delta,
        "streak": streak,
        "top": top,
        "growth": growth,
        "newcomers": newcomers,
        "newcomers_total": newcomers_total,
        "categories": cats,
        "series": series,
    }
