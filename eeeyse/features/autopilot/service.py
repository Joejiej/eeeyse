"""工作任务自动构建的编排器（《工作任务自动构建-设计》§3.1–§3.3）。

确认说明书后按固定顺序推进：组建团队 → 架构师建模 → 发出需求单 → 等待首批数据 → 试跑 → 上线。
每一步幂等；可重试的失败最多 3 次，之后标为 blocked，等用户点「重试」。
调用时机：确认说明书后（后台线程）、数据批次通过校验后、调度器每分钟巡检。
EEEYSE_AUTOPILOT=off 时不自动运行（测试用）；=sync 时在调用者线程里运行。
"""
from __future__ import annotations

import json
import sqlite3
import threading

from eeeyse.data.intake import items as datareq
from eeeyse.core import db
from eeeyse.features.autopilot import modules, schemas
from eeeyse.features import workspace
from eeeyse.core import events, jobs
from eeeyse.core.outputs import wire_schema
from eeeyse.features.autopilot import pipeline
from eeeyse.features.autopilot.errors import StepError  # noqa: F401 —— 兼容旧名 service.StepError
from eeeyse.llm import call

STEPS = [("team", "组建团队"), ("module", "架构师建模"), ("request", "发出需求单"),
         ("data", "等待首批数据"), ("trial", "试跑与自动检查"), ("live", "上线")]
STEP_LABEL = dict(STEPS)
MAX_ATTEMPTS = 3




# ---------------------------------------------------------------- 步骤表

def init_steps(con: sqlite3.Connection, wid: str) -> None:
    now = db.now()
    for s, _ in STEPS:
        con.execute("INSERT OR IGNORE INTO build_step(workspace_id, step, status, updated_at) VALUES (?,?,?,?)",
                    (wid, s, "pending", now))
    con.commit()


def _set(con, wid: str, step: str, status: str, detail: str = "", bump: bool = False) -> None:
    con.execute("UPDATE build_step SET status=?, detail=?, updated_at=?" + (", attempts=attempts+1" if bump else "")
                + " WHERE workspace_id=? AND step=?", (status, (detail or "")[:500], db.now(), wid, step))
    con.commit()


def steps(con: sqlite3.Connection, wid: str) -> list[dict]:
    rows = {r["step"]: dict(r) for r in con.execute("SELECT * FROM build_step WHERE workspace_id=?", (wid,))}
    return [{"step": s, "label": label, "status": rows[s]["status"], "detail": rows[s]["detail"] or "",
             "attempts": rows[s]["attempts"], "updated_at": rows[s]["updated_at"]} for s, label in STEPS if s in rows]


def summary(con: sqlite3.Connection, wid: str) -> dict | None:
    """工作台卡片用：当前卡在哪一步、为什么。"""
    st = steps(con, wid)
    if not st:
        return None
    cur = next((s for s in st if s["status"] != "done"), None)
    return {"done": sum(1 for s in st if s["status"] == "done"), "total": len(st),
            "current": cur, "blocked": bool(cur and cur["status"] in ("blocked", "failed"))}


def _sync_status(con, wid: str) -> None:
    st = {s["step"]: s["status"] for s in steps(con, wid)}
    w = con.execute("SELECT status FROM workspace WHERE id=?", (wid,)).fetchone()
    if not w or w["status"] in ("archived", "paused", "intake", "charter"):
        return
    if st.get("live") == "done":
        new = "active"
    elif st.get("data") == "done":
        new = "trial"
    elif all(st.get(s) == "done" for s in ("team", "module", "request")):
        new = "waiting_data"
    else:
        new = "building"
    if new != w["status"]:
        con.execute("UPDATE workspace SET status=?, updated_at=? WHERE id=?", (new, db.now(), wid))
        con.commit()
        db.event(con, "workspace.status", wid, status=new)


# ---------------------------------------------------------------- 各步骤

HIRE_JD = """<hiring_task>
You are the Concierge, hiring the owner Domain Expert for this work task (see <work_task>). Draft the job description from the charter and the proposed expert in <proposal>. Output JSON only, in Chinese.
</hiring_task>
<fields>
title (≤16 chars); domain (one sentence: the domain boundary); responsibilities (3–6); typical_questions (3–5 questions the user is likely to ask); out_of_scope (2–4 things the expert should refer elsewhere); style (one sentence on how the expert should write for this user).
</fields>"""
HIRE_JD_SCHEMA = wire_schema(schemas.JobDescription)
HIRE_REPLY_SCHEMA = wire_schema(schemas.CandidateReply)
HIRE_FINAL_SCHEMA = wire_schema(schemas.HireFinal)

HIRE_REPLY = """<hiring_task>
You are the candidate Domain Expert being hired for this work task. Read the draft job description in <job_description>. Reply as the candidate: confirm what you understand the job to be, raise boundary questions, and propose additions you consider necessary to serve this user well. Output JSON only, in Chinese.
</hiring_task>
<fields>
understanding (2–3 sentences); boundary_questions (1–3); additions (0–3 responsibilities or practices you would add); first_focus (2–4 things you will look at first once data arrives).
</fields>"""

HIRE_FINAL = """<hiring_task>
You are the Concierge. Finalise the hire using the draft job description and the candidate's reply. Resolve the candidate's boundary questions, accept sensible additions, and write the expert's persona. Output JSON only.
</hiring_task>
<fields>
job: the final job description (same fields as the draft, in Chinese).
decisions: 1–4 short notes in Chinese on how you resolved the candidate's questions and additions.
persona: the expert's persona prompt in English, second person ("You are ..."), 120–250 words: domain boundary, what to evaluate and how, what to refer to other experts, writing style for this user. It will be added to every call this expert makes for this task.
skills: 3–6 skills, each {name (short Chinese), desc (one sentence in Chinese)} — the expert's starting toolkit, refined later through use.
</fields>"""


def _call(con, run, role: str, wid: str, prompt: str, system: str, output, purpose: str) -> dict:
    return call.ask(con, role, prompt, output=output, system=system, purpose=purpose, module=wid, max_tokens=2400,
                    timeout=180, run=run, error=StepError, fail=f"{role} 调用失败").data


def hire(con: sqlite3.Connection, wid: str, *, run=None) -> dict:
    """新聘专家的三轮聘用讨论：主管起草岗位说明 → 候选专家回应 → 主管定稿并写人设与技能。"""
    owner = next((e for e in workspace.get(con, wid)["team"]["experts"] if e["owner"]), None)
    if owner is None:
        raise StepError("任务没有主责专家", retry=False)
    row = con.execute("SELECT * FROM expert WHERE id=?", (owner["id"],)).fetchone()
    job = json.loads(row["job"] or "{}")
    ch = json.loads(con.execute("SELECT charter FROM workspace WHERE id=?", (wid,)).fetchone()["charter"] or "{}")
    proposal = "<proposal>\n" + json.dumps(ch.get("expert", {}), ensure_ascii=False) + "\n</proposal>"
    jd = _call(con, run, "concierge", wid, proposal + "\n\n<your_turn>\nDraft the job description.\n</your_turn>",
               HIRE_JD, schemas.JobDescription, "hiring")
    reply = _call(con, run, "expert", wid, "<job_description>\n" + json.dumps(jd, ensure_ascii=False) +
                  "\n</job_description>\n\n<your_turn>\nReply as the candidate.\n</your_turn>", HIRE_REPLY, schemas.CandidateReply, "hiring")
    final = _call(con, run, "concierge", wid, "<job_description>\n" + json.dumps(jd, ensure_ascii=False) +
                  "\n</job_description>\n<candidate_reply>\n" + json.dumps(reply, ensure_ascii=False) +
                  "\n</candidate_reply>\n\n<your_turn>\nFinalise the hire.\n</your_turn>", HIRE_FINAL, schemas.HireFinal, "hiring")
    fj = final["job"]
    job.update(final=fj, persona=final["persona"], decisions=final["decisions"],
               discussion=[{"who": "concierge", "stage": "岗位说明草稿", "content": jd},
                           {"who": "expert", "stage": "候选专家回应", "content": reply},
                           {"who": "concierge", "stage": "定稿", "content": {"job": fj, "decisions": final["decisions"]}}],
               hired_at=db.now())
    con.execute("UPDATE expert SET name=?, domain=?, job=?, skills=?, status='active' WHERE id=?",
                (fj["title"][:30] or row["name"], fj["domain"][:200] or row["domain"], json.dumps(job, ensure_ascii=False),
                 json.dumps(final["skills"], ensure_ascii=False), owner["id"]))
    con.commit()
    db.event(con, "expert.hired", wid, expert=owner["id"])
    return {"expert": owner["id"], "title": fj["title"]}


def step_team(con, wid, run=None) -> tuple[str, str]:
    owner = next((e for e in workspace.get(con, wid)["team"]["experts"] if e["owner"]), None)
    if owner is None:
        raise StepError("说明书没有安排主责专家", retry=False)
    if owner["status"] == "pending_hire":
        r = hire(con, wid, run=run)
        return "done", f"新聘专家「{r['title']}」完成聘用讨论，已在岗"
    return "done", f"复用专家「{owner['name']}」"


def step_module(con, wid, run=None) -> tuple[str, str]:
    cur = modules.current(con, wid)
    if cur is None:
        try:
            cur = modules.draft(con, wid, run=run)
        except modules.ModuleError as e:
            raise StepError(str(e)) from None
    s = cur["spec"]
    return "done", f"{'排行型' if s['kind'] == 'ranked' else '信息流型'}：{s['entity']['name']}，{len(s['fields'])} 个字段、{len(s['categories'])} 个分类"


def step_request(con, wid, run=None) -> tuple[str, str]:
    try:
        req = datareq.issue(con, wid)
    except datareq.RequestError as e:
        raise StepError(str(e)) from None
    return "done", f"需求单 {req['id']} 已发出，等待数据获取一侧接单"


def step_data(con, wid, run=None) -> tuple[str, str]:
    if datareq.has_accepted(con, wid):
        b = next(b for b in datareq.batches(con, wid, 50) if b["status"] == "accepted")
        return "done", f"首批数据已到达：{b['period']}，{b['items']} 条"
    req = datareq.for_workspace(con, wid)
    if req is None:
        raise StepError("没有有效的需求单", retry=False)
    last = next(iter(datareq.batches(con, wid, 1)), None)
    if req["status"] == "unable":
        return "waiting", "数据获取一侧回复无法满足：" + (req["note"] or "未说明原因")
    if last and last["status"] == "rejected":
        return "waiting", f"批次 {last['id']} 被拒收：" + "；".join(last["errors"][:2])
    return "waiting", {"issued": "需求单已发出，等待接单", "accepted": "数据获取一侧已接单，等待首批数据",
                       "delivering": "等待首批数据"}.get(req["status"], "等待首批数据") + f"（{req['id']}）"


def step_trial(con, wid, run=None) -> tuple[str, str]:
    return pipeline.trial(con, wid, run=run)


def step_live(con, wid, run=None) -> tuple[str, str]:
    con.execute("UPDATE module_def SET status='active' WHERE workspace_id=? AND status='valid'", (wid,))
    con.commit()
    return "done", "已上线，按说明书的节奏每天运行"


RUNNERS = {"team": step_team, "module": step_module, "request": step_request, "data": step_data,
           "trial": step_trial, "live": step_live}


# ---------------------------------------------------------------- 推进

_again: set[str] = set()
_guard = threading.Lock()


def _lock(wid: str) -> threading.Lock:
    return jobs.lock("autopilot:" + wid)


def advance(con: sqlite3.Connection, wid: str, *, run=None) -> list[dict]:
    """从第一个未完成的步骤开始推进，直到需要等待、失败或全部完成。返回最新的步骤表。"""
    lk = _lock(wid)
    if not lk.acquire(blocking=False):
        with _guard:
            _again.add(wid)                      # 正在推进：结束后再推进一轮（例如期间有新数据）
        return steps(con, wid)
    try:
        while True:
            w = con.execute("SELECT status FROM workspace WHERE id=?", (wid,)).fetchone()
            if not w or w["status"] in ("intake", "charter", "archived", "paused"):
                break
            init_steps(con, wid)
            cur = next((s for s in steps(con, wid) if s["status"] != "done"), None)
            if cur is None or cur["status"] == "blocked":
                break
            _set(con, wid, cur["step"], "running", cur["detail"], bump=True)
            try:
                status, detail = RUNNERS[cur["step"]](con, wid, run)
            except StepError as e:
                attempts = cur["attempts"] + 1
                final = (not e.retry) or attempts >= MAX_ATTEMPTS
                _set(con, wid, cur["step"], "blocked" if final else "failed", str(e))
                db.event(con, "build.failed", wid, step=cur["step"], error=str(e)[:200], attempts=attempts)
                _sync_status(con, wid)
                break
            except Exception as e:  # noqa: BLE001 —— 未预料的错误也不能让编排器崩溃
                _set(con, wid, cur["step"], "blocked", f"内部错误：{type(e).__name__}: {e}"[:400])
                _sync_status(con, wid)
                break
            _set(con, wid, cur["step"], status, detail)
            if status == "done":
                con.execute("UPDATE build_step SET attempts=0 WHERE workspace_id=? AND step=?", (wid, cur["step"]))
                con.commit()
                db.event(con, "build.step", wid, step=cur["step"])
            _sync_status(con, wid)
            if status != "done":
                break
    finally:
        lk.release()
    with _guard:
        again = wid in _again
        _again.discard(wid)
    if again:
        return advance(con, wid, run=run)
    return steps(con, wid)


def retry(con: sqlite3.Connection, wid: str) -> None:
    con.execute("UPDATE build_step SET status='pending', attempts=0 WHERE workspace_id=? AND status IN ('blocked', 'failed')", (wid,))
    con.commit()


_new_con = db.new_con          # 兼容旧名


def kick(wid: str) -> None:
    """在后台推进一个任务。"""
    jobs.submit(f"autopilot-{wid}", lambda con: advance(con, wid))


def on_workspace_confirmed(ev: events.Event) -> None:
    """订阅「任务已确认」：建好构建步骤并开始推进。"""
    init_steps(ev.con, ev.workspace_id)
    kick(ev.workspace_id)


def on_batch_accepted(ev: events.Event) -> None:
    """订阅「批次已入库」：继续推进（等待数据的步骤会往下走）。"""
    kick(ev.workspace_id)


# ---------------------------------------------------------------- 调度器

def tick(con: sqlite3.Connection) -> dict:
    """巡检一次：处理文件收件箱；推进未完成的任务（失败可重试的、等待数据的）；到点的每日运行。"""
    got = datareq.scan_inbox(con)
    woken = {g["workspace_id"] for g in got if g.get("status") == "accepted"}
    for r in con.execute("SELECT DISTINCT b.workspace_id FROM build_step b JOIN workspace w ON w.id = b.workspace_id "
                         "WHERE b.status IN ('pending', 'failed', 'waiting') AND w.status NOT IN ('archived', 'paused')").fetchall():
        woken.add(r["workspace_id"])
    for wid in sorted(woken):
        advance(con, wid)
    daily = []
    try:
        daily = pipeline.due_runs(con)
        for wid in daily:
            pipeline.daily(con, wid)
    except ImportError:
        pass
    return {"inbox": got, "advanced": sorted(woken), "daily": daily}
