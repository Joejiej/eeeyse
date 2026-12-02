"""专家日评（规格 §4.2）：任务的主责专家每天从当天数据里挑 3–5 个项目，给出评价、组合、启发与「对你」的建议。

- 依据：当天快照（增长榜、总榜、分类增长）、速读卡（由 README 提炼）、用户画像（runner 自动注入）、任务说明书（<work_task>）。
- 每条判断必须带依据；与上一份日评相比的变化写在 change 里。
- 每个快照日一份，可重新生成；保留历史。
"""
from __future__ import annotations

import json
import sqlite3

from eeeyse.core import config, jobs
from eeeyse.data.sources import items
from eeeyse.core import db
from eeeyse.features.daily import report
from eeeyse.features import workspace
from eeeyse.features import profile
from eeeyse.llm import settings
from eeeyse.llm import call
from eeeyse.core.outputs import wire_schema
from eeeyse.features.daily import schemas

VERDICTS = ["值得投入", "值得关注", "观望", "谨慎"]
_S = {"type": "string"}
_EV = {"type": "array", "minItems": 1, "maxItems": 4, "items": _S}
REVIEW_SCHEMA = wire_schema(schemas.DailyReview)

REVIEW_SYSTEM = """<daily_review_task>
Write today's expert commentary (专家日评) for this work task. You are its owner Domain Expert. Pick the 3–5 projects most worth the user's attention today from <candidates> — favour new entrants, big movers, projects with new information, and anything on the user's watchlist — and judge them professionally. Quality over coverage.
</daily_review_task>

<sections>
- headline: one sentence (at most 40 Chinese characters) with today's single most important expert judgment.
- projects (3–5): project = the exact identifier that starts its line in <candidates> (for repositories, "owner/name"); verdict ∈ 值得投入 / 值得关注 / 观望 / 谨慎; prospects (where it can go); flaws (defects and risks — always write them, never only praise); fit (who should use it, for what); confidence ∈ 高 / 中 / 低; evidence (1–4 short citations); change versus <previous_review> ("新评" if not reviewed before, otherwise 上调 / 下调 / 维持 + the reason).
- combos (0–3): how two or more of today's projects work together — combo, what it enables, caveats (overlap or competition), evidence.
- insights (1–3): a pattern, concept or method worth learning from today's information — title, one-line insight, explain, evidence.
- for_you (1–3): what the user can try, watch or learn now, tied to their profile and this task's goal — suggestion, why_you (name the profile or task field it relates to), effort ∈ 小 / 中 / 大, evidence.
</sections>

<evidence_rules>
Every judgment needs evidence. Cite only what you were given, in forms like "2026-11-25 快照：今日 +1715 星", "速读卡：……", "README：……", "画像：学习目标 Agent 工程化". Figures must match <candidates> exactly. If you go beyond the material from your own domain knowledge, label it "领域知识：……" and lower your confidence accordingly. Drop any judgment you cannot support.
</evidence_rules>

<language>
Write in Chinese; keep project names, code and product names as they are. Plain text only, no Markdown.
</language>"""

_lock = jobs.lock("review")          # 同一时间只写一份专家日评


class ReviewError(RuntimeError):
    pass


def _clip(v, n: int) -> str:
    s = str(v or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def _evs(v) -> list[str]:
    return [x for x in (_clip(i, 160) for i in (v if isinstance(v, list) else [])) if x][:4]


def candidates(con: sqlite3.Connection, wid: str) -> tuple[str, dict, set[str]]:
    """候选项目与依据材料：增长榜、总榜、分类增长、关注列表；附速读卡。"""
    d = report.daily(con)
    cfg = config.load()
    rows: dict[str, dict] = {}
    tags: dict[str, list[str]] = {}

    def add(r, tag):
        rows.setdefault(r["full_name"], r)
        tags.setdefault(r["full_name"], []).append(tag)

    for r in d["growth"]:
        add(r, f"增长榜 #{r['rank']}")
    for r in d["top"]:
        add(r, f"总榜 #{r['rank']}")
    for key, c in d["categories"].items():
        for r in c["growth"]:
            add(r, f"{report.CAT[key]}增长 #{r['rank']}")
    watch = (profile.get_layer(con, "task", wid).get("watchlist") or [])
    lines = []
    for name, r in rows.items():
        c = report.card(cfg, name) or {}
        g = f"今日 +{r['delta']}" + (f"（{r['growth_pct']}%）" if r.get("growth_pct") else "") if r.get("delta") is not None else ""
        lines.append(f"- {name} | {'、'.join(tags[name])}{' | 关注列表' if name in watch else ''} | {report.CAT.get(r['category'], r['category'])} | "
                     f"★{r['stars']} {g} | 语言 {r.get('language') or '—'} | 创建 {(r.get('created_at') or '')[:10]}")
        if c:
            lines.append(f"  速读卡：{c.get('tagline', '')}。{c.get('what', '')}")
            if c.get("highlights"):
                lines.append("  亮点：" + "；".join(c["highlights"][:4]))
            if c.get("caution"):
                lines.append(f"  注意：{c['caution']}")
        else:
            lines.append(f"  简介：{_clip(r.get('description'), 200)}（尚无速读卡）")
    mode = (f"growth = star change since the previous snapshot {d['baseline_date']}" if d["growth_mode"] == "snapshot_delta"
            else "growth = average stars per day for recently created repositories")
    ctx = (f"<candidates>\nSnapshot {d['date']} (captured {d['captured_at'][:16]}), {d['universe_size']} candidate repositories; {mode}.\n"
           + "\n".join(lines) + "\n</candidates>")
    return ctx, d, set(rows)


def candidates_generic(con: sqlite3.Connection, wid: str, period: str | None = None) -> tuple[str, str, dict[str, str]]:
    """通用模块的候选：当期重点条目与其他新增条目（最多 20 条），附速读卡与摘要。"""
    try:
        snap = items.snapshot(con, wid, period)
    except items.ItemsError as e:
        raise ReviewError(str(e)) from None
    s = snap["module"]["spec"]
    cats = {c["id"]: c["label"] for c in s["categories"]}
    by_id = {i["id"]: i for i in snap["items"]}
    pick = [by_id[i] for i in snap["focus"]]
    pick += [i for i in snap["items"] if i["new"] and i["id"] not in snap["focus"]][:max(0, 20 - len(pick))]
    lines, alias = [], {}
    for n, it in enumerate(pick):
        sid = f"i{n + 1}"
        for a in (sid, it["key"], it["title"]):
            alias.setdefault(a, it["key"])
        lines.append(f"- {sid} | " + items.line(it, s, cats).split(" | ", 1)[1])
        c = it.get("card") or {}
        if c.get("what"):
            lines.append(f"  卡片正文：{c['what']}")
        if c.get("highlights"):
            lines.append("  亮点：" + "；".join(c["highlights"][:4]))
        if c.get("caution"):
            lines.append(f"  注意：{c['caution']}")
    ctx = (f"<candidates>\n{s['name']} · period {snap['period']}" + (f" (previous {snap['prev']})" if snap["prev"] else "") +
           ". Identifier first on each line.\n" + "\n".join(lines) + "\n</candidates>")
    return ctx, snap["period"], alias


def _previous(con, wid: str, day: str) -> dict | None:
    r = con.execute("SELECT day, data FROM expert_review WHERE workspace_id=? AND day < ? ORDER BY day DESC, id DESC LIMIT 1",
                    (wid, day)).fetchone()
    return {"day": r["day"], "data": json.loads(r["data"])} if r else None


def _previous_text(prev: dict | None) -> str:
    if not prev:
        return "<previous_review>\nNone — this is the first review; use change = \"新评\".\n</previous_review>"
    lines = [f"- {p['project']}: {p['verdict']}（置信度 {p['confidence']}）" for p in prev["data"].get("projects", [])]
    return f"<previous_review day=\"{prev['day']}\">\n" + "\n".join(lines) + "\n</previous_review>"


def sanitize(data: dict, known: set[str]) -> dict | None:
    if not isinstance(data, dict):
        return None
    projects = []
    for p in (data.get("projects") or [])[:5]:
        if not isinstance(p, dict) or p.get("project") not in known:
            continue
        projects.append({"project": p["project"], "verdict": p.get("verdict") if p.get("verdict") in VERDICTS else "观望",
                         "prospects": _clip(p.get("prospects"), 400), "flaws": _clip(p.get("flaws"), 400),
                         "fit": _clip(p.get("fit"), 300), "confidence": p.get("confidence") if p.get("confidence") in ("高", "中", "低") else "中",
                         "evidence": _evs(p.get("evidence")), "change": _clip(p.get("change"), 160)})
    if not projects:
        return None
    combos = [{"projects": [x for x in c.get("projects", []) if isinstance(x, str)][:4], "combo": _clip(c.get("combo"), 400),
               "enables": _clip(c.get("enables"), 300), "caveats": _clip(c.get("caveats"), 300), "evidence": _evs(c.get("evidence"))}
              for c in (data.get("combos") or [])[:3] if isinstance(c, dict)]
    insights = [{"title": _clip(i.get("title"), 40), "insight": _clip(i.get("insight"), 200), "explain": _clip(i.get("explain"), 600),
                 "evidence": _evs(i.get("evidence"))} for i in (data.get("insights") or [])[:3] if isinstance(i, dict)]
    for_you = [{"suggestion": _clip(f.get("suggestion"), 300), "why_you": _clip(f.get("why_you"), 300),
                "effort": f.get("effort") if f.get("effort") in ("小", "中", "大") else "中", "evidence": _evs(f.get("evidence"))}
               for f in (data.get("for_you") or [])[:3] if isinstance(f, dict)]
    return {"headline": _clip(data.get("headline"), 80), "projects": projects, "combos": [c for c in combos if len(c["projects"]) >= 2],
            "insights": insights, "for_you": for_you}


def _row(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "at": r["at"], "day": r["day"], "expert_id": r["expert_id"],
            "review": json.loads(r["data"]), "meta": json.loads(r["meta"]) if r["meta"] else {}}


def latest(con: sqlite3.Connection, wid: str) -> dict | None:
    r = con.execute("SELECT * FROM expert_review WHERE workspace_id=? ORDER BY day DESC, id DESC LIMIT 1", (wid,)).fetchone()
    return _row(r) if r else None


def _owner(con, wid: str) -> dict | None:
    return next((e for e in workspace.get(con, wid)["team"]["experts"] if e["owner"]), None)


def has_model(con: sqlite3.Connection) -> bool:
    settings._ensure(con)
    r = con.execute("SELECT provider_id, model FROM role_model WHERE role='expert'").fetchone()
    return bool(r and r["provider_id"] and r["model"])


def _github(con, wid: str) -> bool:
    return workspace.data_module(con, wid) == report.MODULE


def state(con: sqlite3.Connection, wid: str) -> dict:
    if _github(con, wid):
        days = report.days(con)
        day = days[-1] if days else None
    else:
        day = items.latest_period(con, wid)
    cur = latest(con, wid)
    return {"current": cur, "day": day, "stale": cur is None or cur["day"] != day, "generating": _lock.locked(),
            "has_model": has_model(con), "expert": _owner(con, wid)}


def generate(con: sqlite3.Connection, wid: str, *, run=None, period: str | None = None) -> dict:
    if not _lock.acquire(blocking=False):
        raise ReviewError("专家正在写日评，请稍候")
    try:
        if _github(con, wid):
            ctx, d, known = candidates(con, wid)
            day = d["date"]
        else:
            ctx, day, alias = candidates_generic(con, wid, period)
            known = set(alias)
        prev = _previous(con, wid, day)
        prompt = ctx + "\n\n" + _previous_text(prev) + "\n\n<your_turn>\nWrite today's expert commentary now.\n</your_turn>"
        r = call.ask(con, "expert", prompt, output=schemas.DailyReview, system=REVIEW_SYSTEM, purpose="expert_review", module=wid,
                     max_tokens=4000, timeout=300, run=run, error=ReviewError, fail="")
        data = sanitize(r.data, known)
        if data is None:
            raise ReviewError("专家选的项目都不在今天的候选里")
        if not _github(con, wid):                    # 短编号 / 标题 → 条目主键
            for p in data["projects"]:
                p["project"] = alias[p["project"]]
            for c in data["combos"]:
                c["projects"] = [alias.get(x, x) for x in c["projects"]]
        owner = _owner(con, wid)
        meta = {"model": r.model, "provider_id": r.provider_id, "fallback": r.used_fallback, "latency_ms": r.latency_ms,
                "tokens_in": r.tokens_in, "tokens_out": r.tokens_out, "previous_day": prev["day"] if prev else None}
        cur = con.execute("INSERT INTO expert_review(at, workspace_id, day, expert_id, data, meta) VALUES (?,?,?,?,?,?)",
                          (db.now(), wid, day, owner["id"] if owner else None, json.dumps(data, ensure_ascii=False),
                           json.dumps(meta, ensure_ascii=False)))
        con.commit()
        db.event(con, "expert_review", wid, day=day, projects=len(data["projects"]))
        return _row(con.execute("SELECT * FROM expert_review WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        _lock.release()


def history(con: sqlite3.Connection, wid: str, project: str) -> list[dict]:
    """某个项目的历次评价（项目详情里展示）。"""
    out = []
    for r in con.execute("SELECT day, data FROM expert_review WHERE workspace_id=? ORDER BY day DESC, id DESC", (wid,)):
        seen_day = set()
        for p in json.loads(r["data"]).get("projects", []):
            if p["project"] == project and r["day"] not in seen_day:
                out.append({"day": r["day"], "verdict": p["verdict"], "confidence": p["confidence"], "change": p["change"]})
                seen_day.add(r["day"])
    return out
