"""通用模块的每日流水线、试跑与自动检查、成果数据（《工作任务自动构建-设计》§3.7、§3.8）。

步骤：取当期批次 → 分类与相关性（分析）→ 速读卡（编辑）→ 审校 → 专家日评 → 今日概览（主管）。
各步失败按设计降级，不让整期失败；试跑结束后按 §3.8 做自动检查，全部通过才上线。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime

from eeeyse.core import db
from eeeyse.data.sources.items import (FOCUS_N, ItemsError, _cards, _items, _metrics, data_context, feed, item_detail,  # noqa: F401
                                       latest_period, line, module_of, periods, snapshot)
from eeeyse.features.autopilot import modules, schemas
from eeeyse.features.autopilot.errors import StepError
from eeeyse.llm import call
from eeeyse.features import home
from eeeyse.features import daily as daily_reports
from eeeyse.core.outputs import wire_schema

CLASSIFY_CHUNK = 25
CARD_CHUNK = 4
APPROVE_RATE = 0.8


PipelineError = ItemsError           # 兼容旧名：数据层的查询错误


def _call(con, run, role, wid, prompt, system, output, purpose, max_tokens=3000):
    return call.ask(con, role, prompt, output=output, system=system, purpose=purpose, module=wid, max_tokens=max_tokens,
                    timeout=240, run=run, error=PipelineError, fail="").data


CLASSIFY_SYSTEM = """<classify_task>
Classify this period's items for the work task and score how relevant each is to the task's goal and the user's profile. Output JSON only.
</classify_task>
<rules>
- category: one id from <categories>, or "other" if none fits.
- relevance: 0.0–1.0. 1.0 = squarely in the task's focus and directly useful for the user's goal; 0.0 = out of scope.
- reason: one short Chinese phrase.
- Return every item in <items>; key = the item's identifier exactly as given (i1, i2, ...).
</rules>"""
CLASSIFY_SCHEMA = wire_schema(schemas.Classify)


def classify(con, wid: str, snap: dict, run=None) -> dict:
    s = snap["module"]["spec"]
    ids = {c["id"] for c in s["categories"]}
    todo = [i for i in snap["items"] if i["category"] is None or i["relevance"] is None]
    cats = "\n".join(f"- {c['id']}: {c['label']} — {c['desc']}" for c in s["categories"])
    done = 0
    for k in range(0, len(todo), CLASSIFY_CHUNK):
        chunk = todo[k:k + CLASSIFY_CHUNK]
        keyed = {f"i{n + 1}": i for n, i in enumerate(chunk)}          # 短编号：模型抄不错，内部再映射回主键
        body = "\n".join(f"- {sid} | {i['title'][:160]}" + (f" | {i['summary'][:300]}" if i["summary"] else "") for sid, i in keyed.items())
        data = _call(con, run, "analyst", wid, f"<categories>\n{cats}\n</categories>\n\n<items>\n{body}\n</items>",
                     CLASSIFY_SYSTEM, schemas.Classify, "classify")
        for r in data.get("items") or []:
            it = keyed.get(r.get("key"))
            if not it:
                continue
            cat = r["category"] if r["category"] in ids else "other"
            rel = max(0.0, min(1.0, float(r["relevance"])))
            con.execute("UPDATE item SET category=?, relevance=? WHERE id=?", (cat, rel, it["id"]))
            it["category"], it["relevance"] = cat, rel
            done += 1
        con.commit()
    return {"classified": done, "pending": len(todo) - done}


CARDS_SYSTEM = """<card_task>
Write briefing cards (速读卡) for the items in <items>, for this work task and this user. Use only the material given for each item; every number, name and claim must appear in that material. If the material is thin, write less rather than guess. Output JSON only, in Chinese (keep names and code as they are).
</card_task>
<fields>
- tagline: one line (≤ 30 Chinese characters) saying what it is and for whom.
- what: 2–3 sentences on what it is / what it says.
- highlights: 2–4 concrete points.
- why_matters: why it matters for this task's goal.
- audience: who should read or use it.
- caution: limits, risks or caveats stated or implied by the material.
- sources: which material you used, e.g. "字段 summary", "附件 abstract".
Write only the fields listed in <card_fields>, plus key and sources. key = the item's identifier after "###" exactly as given (i1, i2, ...).
</fields>"""
REVIEW_CARDS_SYSTEM = """<card_review_task>
Check each card in <cards> against its item's material in <items>. A card fails if it states a number, name or claim the material does not support, exaggerates, or omits an important caveat the material states. Output JSON only.
</card_review_task>
<fields>
verdicts: one per card — key, ok (true/false), issues (short Chinese notes; empty when ok).
</fields>"""
REVIEW_CARDS_SCHEMA = wire_schema(schemas.ReviewCards)


def _card_schema(fields: list[str]) -> dict:
    return wire_schema(schemas.cards_model(fields))


def _material(con, it: dict, sid: str, limit: int = 3500) -> tuple[str, str]:
    rows = con.execute("SELECT name, content, sha FROM item_attachment WHERE item_id=? ORDER BY name", (it["id"],)).fetchall()
    fields = {k: v for k, v in it["fields"].items() if v not in (None, "", [])}
    text = f"### {sid} · {it['title'][:120]}\n字段：{json.dumps(fields, ensure_ascii=False)[:1500]}"
    for name, mm in it["metrics"].items():
        if "value" in mm:
            text += f"\n指标 {name} = {mm['value']:g}" + (f"（较上期 {mm['delta']:+g}）" if mm.get("delta") is not None else "")
    for r in rows:
        text += f"\n附件 {r['name']}：\n{r['content'][:limit]}"
    sha = "|".join(r["sha"] for r in rows) or "fields"
    return text, sha


def write_cards(con, wid: str, snap: dict, run=None) -> dict:
    s = snap["module"]["spec"]
    fields = [f for f in s["cards"]["fields"] if f in modules.CARD_FIELDS]
    by_id = {i["id"]: i for i in snap["items"]}
    focus = [by_id[i] for i in snap["focus"]]
    existing = _cards(con, [i["id"] for i in focus])
    todo = []
    for it in focus:
        text, sha = _material(con, it, "x")
        old = con.execute("SELECT source_sha, status FROM item_card WHERE item_id=? AND lang='zh'", (it["id"],)).fetchone()
        if old and old["source_sha"] == sha and old["status"] == "approved":
            continue
        todo.append((it, sha))
    written = approved = 0
    issues: list[str] = []
    for k in range(0, len(todo), CARD_CHUNK):
        chunk = todo[k:k + CARD_CHUNK]
        keyed = {f"i{n + 1}": (it, sha) for n, (it, sha) in enumerate(chunk)}     # 短编号
        mat = "\n\n".join(_material(con, it, sid)[0] for sid, (it, _) in keyed.items())
        data = _call(con, run, "editor", wid, f"<card_fields>{', '.join(fields)}</card_fields>\n\n<items>\n{mat}\n</items>",
                     CARDS_SYSTEM, schemas.cards_model(fields), "cards", max_tokens=3500)
        cards = [c for c in (data.get("cards") or []) if c.get("key") in keyed]
        if not cards:
            continue
        verdicts = {}
        try:
            rv = _call(con, run, "reviewer", wid, f"<items>\n{mat}\n</items>\n\n<cards>\n{json.dumps(cards, ensure_ascii=False)}\n</cards>",
                       REVIEW_CARDS_SYSTEM, schemas.ReviewCards, "card_review")
            verdicts = {v["key"]: v for v in rv.get("verdicts") or []}
        except PipelineError as e:
            issues.append(f"审校调用失败：{e}")
        for c in cards:
            it, sha = keyed[c["key"]]
            v = verdicts.get(c["key"])
            ok = bool(v and v["ok"])
            card = {f: c.get(f) for f in fields + ["sources"] if c.get(f)}
            con.execute("INSERT OR REPLACE INTO item_card(item_id, lang, card, status, source_sha, review, written_at) VALUES (?,?,?,?,?,?,?)",
                        (it["id"], "zh", json.dumps(card, ensure_ascii=False), "approved" if ok else "withdrawn", sha,
                         json.dumps(v or {"ok": False, "issues": ["未经审校"]}, ensure_ascii=False), db.now()))
            written += 1
            approved += ok
        con.commit()
    kept = sum(1 for c in existing.values() if c["status"] == "approved")
    if todo and written == 0:
        raise PipelineError(f"编辑没有返回能对应上条目的速读卡（需要写 {len(todo)} 张）")
    return {"written": written, "approved": approved, "kept": kept, "issues": issues}


# ---------------------------------------------------------------- 运行

def run_pipeline(con: sqlite3.Connection, wid: str, kind: str = "daily", period: str | None = None, *, run=None) -> dict:
    snap = snapshot(con, wid, period)
    period = snap["period"]
    rid = con.execute("INSERT INTO run(workspace_id, period, kind, status, steps, started_at) VALUES (?,?,?,?,?,?)",
                      (wid, period, kind, "running", "{}", db.now())).lastrowid
    con.commit()
    steps: dict[str, dict] = {"data": {"ok": True, "detail": f"{period}：{len(snap['items'])} 条，其中新增 {sum(1 for i in snap['items'] if i['new'])} 条"}}

    def save():
        con.execute("UPDATE run SET steps=? WHERE id=?", (json.dumps(steps, ensure_ascii=False), rid))
        con.commit()

    for name, fn in (("classify", lambda: classify(con, wid, snap, run)),
                     ("cards", lambda: write_cards(con, wid, snapshot(con, wid, period), run))):
        try:
            steps[name] = {"ok": True, **fn()}
        except PipelineError as e:
            steps[name] = {"ok": False, "error": str(e)}
        save()
    c = steps.get("cards", {})
    steps["review"] = {"ok": bool(c.get("ok")) and not c.get("issues"),
                       "detail": f"审校通过 {c.get('approved', 0)} / {c.get('written', 0)}" if c.get("ok") else "速读卡未生成，跳过审校"}
    try:
        cur = daily_reports.generate_review(con, wid, run=run, period=period)
        steps["expert"] = {"ok": True, "projects": [p["project"] for p in cur["review"]["projects"]]}
    except daily_reports.ReviewError as e:
        steps["expert"] = {"ok": False, "error": str(e)}
    save()
    try:
        home.generate(con, wid, run=run)
        steps["home"] = {"ok": True}
    except home.HomeError as e:
        steps["home"] = {"ok": False, "error": str(e)}
    ok = all(steps[s]["ok"] for s in ("classify", "cards", "review"))
    con.execute("UPDATE run SET status=?, steps=?, finished_at=? WHERE id=?",
                ("done" if ok else "failed", json.dumps(steps, ensure_ascii=False), db.now(), rid))
    con.commit()
    db.event(con, "run." + kind, wid, period=period, ok=ok)
    return {"id": rid, "period": period, "kind": kind, "ok": ok, "steps": steps}


def trial_checks(con: sqlite3.Connection, wid: str, res: dict) -> list[dict]:
    m = module_of(con, wid)
    st = res["steps"]
    n_items = con.execute("SELECT items FROM batch WHERE module_id=? AND status='accepted' AND period=? ORDER BY received_at DESC LIMIT 1",
                          (m["id"], res["period"])).fetchone()
    c = st.get("cards", {})
    written = c.get("written", 0) + c.get("kept", 0)
    approved = c.get("approved", 0) + c.get("kept", 0)
    snap = snapshot(con, wid, res["period"])
    keys = {i["key"] for i in snap["items"]}
    exp = st.get("expert", {})
    return [
        {"name": "数据量", "ok": bool(n_items and n_items["items"] >= m["spec"]["checks"]["min_items"]),
         "detail": f"{n_items['items'] if n_items else 0} 条（下限 {m['spec']['checks']['min_items']}）"},
        {"name": "流水线", "ok": all(st.get(s, {}).get("ok") for s in ("classify", "cards", "review")),
         "detail": "；".join(f"{s} {'成功' if st.get(s, {}).get('ok') else '失败：' + str(st.get(s, {}).get('error') or st.get(s, {}).get('detail') or '')}"
                            for s in ("classify", "cards", "review"))},
        {"name": "审校通过率", "ok": written > 0 and approved / written >= APPROVE_RATE,
         "detail": f"{approved} / {written}（门槛 {int(APPROVE_RATE * 100)}%）"},
        {"name": "专家日评有据", "ok": (not exp.get("ok")) or all(p in keys for p in exp.get("projects", [])),
         "detail": "未生成日评（降级发布）" if not exp.get("ok") else f"{len(exp.get('projects', []))} 个项目均来自当期条目"},
    ]


def trial(con: sqlite3.Connection, wid: str, *, run=None) -> tuple[str, str]:
    try:
        res = run_pipeline(con, wid, "trial", run=run)
    except PipelineError as e:
        raise StepError(str(e)) from None
    checks = trial_checks(con, wid, res)
    con.execute("UPDATE run SET checks=? WHERE id=?", (json.dumps(checks, ensure_ascii=False), res["id"]))
    con.commit()
    bad = [c for c in checks if not c["ok"]]
    if bad:
        raise StepError("自动检查未通过：" + "；".join(f"{c['name']}（{c['detail']}）" for c in bad), retry=False)
    return "done", f"试跑 {res['period']} 通过全部 {len(checks)} 项自动检查"


def daily(con: sqlite3.Connection, wid: str, *, run=None) -> dict | None:
    try:
        return run_pipeline(con, wid, "daily", run=run)
    except PipelineError:
        return None


def due_runs(con: sqlite3.Connection, now: datetime | None = None) -> list[str]:
    """运行中的通用任务：有比上次运行更新的一期数据，且到了说明书的出稿时间（数据晚到则立即运行）。"""
    now = now or datetime.now()
    out = []
    for w in con.execute("SELECT id FROM workspace WHERE status='active'").fetchall():
        m = module_of(con, w["id"])
        if m is None:
            continue
        ps = periods(con, m["id"])
        if not ps:
            continue
        last = con.execute("SELECT max(period) FROM run WHERE workspace_id=? AND status IN ('done', 'failed', 'running')",
                           (w["id"],)).fetchone()[0]
        if last and last >= ps[-1]:
            continue
        at = m["spec"]["cadence"]["at"]
        pday = date.fromisoformat(ps[-1])
        if pday < now.date() or now.strftime("%H:%M") >= at:
            out.append(w["id"])
    return out


def runs(con: sqlite3.Connection, wid: str, limit: int = 10) -> list[dict]:
    return [{"id": r["id"], "period": r["period"], "kind": r["kind"], "status": r["status"], "started_at": r["started_at"],
             "finished_at": r["finished_at"], "steps": json.loads(r["steps"] or "{}"), "checks": json.loads(r["checks"] or "null")}
            for r in con.execute("SELECT * FROM run WHERE workspace_id=? ORDER BY id DESC LIMIT ?", (wid, limit))]
