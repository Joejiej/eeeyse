"""研讨室（《研讨室-设计》）：用户与主责专家围绕一个专项讨论、试验、出报告。

- 隔离：研讨室的对话、材料、试验产出不进入任务群聊、每日流水线与画像；只有用户「采纳」才流出。
- 专家只读：开室日的数据快照、本研讨室的材料、本研讨室的试验结果。
- 试验一律需要用户批准；A 档调用只读分析工具，B 档在沙箱里运行 Python（见 sandbox.py）。
"""
from __future__ import annotations

import contextlib
import json
import secrets
import sqlite3

from eeeyse.core import genui, jobs
from eeeyse.core import config
from eeeyse.core import db
from eeeyse.data.sources.github import cards
from eeeyse.features.rooms import tools as room_tools
from eeeyse.features import workspace
from eeeyse.features.rooms import sandbox
from eeeyse.features import profile
from eeeyse.core.outputs import wire_schema
from eeeyse.features.rooms import schemas
from eeeyse.llm import call

MAX_UPLOAD = 1_000_000
UPLOAD_EXT = (".md", ".txt", ".csv", ".json", ".tsv")
HISTORY_N = 16


class RoomError(ValueError):
    pass


def _lock(rid: str):
    return jobs.lock("room:" + rid)


def _clip(v, n: int) -> str:
    s = str(v or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


# ---------------------------------------------------------------- 研讨室

def _row(con, rid: str) -> sqlite3.Row:
    r = con.execute("SELECT * FROM room WHERE id=?", (rid,)).fetchone()
    if r is None:
        raise RoomError(f"没有研讨室 {rid}")
    return r


def create(con: sqlite3.Connection, wid: str, title: str, question: str = "", success: str = "", pin: str | None = None) -> dict:
    if not workspace.exists(con, wid):
        raise RoomError(f"没有工作任务 {wid}")
    title = _clip(title, 60)
    if not title:
        raise RoomError("研讨室需要一个标题")
    rid = "r-" + secrets.token_hex(3)
    now = db.now()
    con.execute("INSERT INTO room(id, workspace_id, title, question, success, snapshot_day, status, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)", (rid, wid, title, _clip(question, 600), _clip(success, 400),
                                               room_tools.snapshot_day(con, wid), "open", now, now))
    con.commit()
    db.event(con, "room.created", wid, room=rid)
    if pin:
        with contextlib.suppress(RoomError):
            pin_item(con, rid, pin)
    return get(con, rid)


def list_rooms(con: sqlite3.Connection, wid: str) -> list[dict]:
    out = []
    for r in con.execute("SELECT * FROM room WHERE workspace_id=? ORDER BY (status='open') DESC, updated_at DESC", (wid,)):
        def n(t: str, rid: str = r["id"]) -> int:
            return con.execute(f"SELECT count(*) FROM {t} WHERE room_id=?", (rid,)).fetchone()[0]
        out.append({"id": r["id"], "title": r["title"], "question": r["question"], "status": r["status"],
                    "snapshot_day": r["snapshot_day"], "updated_at": r["updated_at"], "messages": n("room_message"),
                    "materials": n("room_material"), "experiments": n("experiment"), "reports": n("room_report")})
    return out


def _msg(r) -> dict:
    return {"id": r["id"], "at": r["at"], "sender": r["sender"], "text": r["text"],
            "blocks": json.loads(r["blocks"]) if r["blocks"] else [], "meta": json.loads(r["meta"]) if r["meta"] else {}}


def _exp(r) -> dict:
    return {"id": r["id"], "tier": r["tier"], "title": r["title"], "plan": json.loads(r["plan"]), "code": r["code"],
            "status": r["status"], "result": json.loads(r["result"]) if r["result"] else None, "message_id": r["message_id"],
            "created_at": r["created_at"], "decided_at": r["decided_at"], "finished_at": r["finished_at"]}


def _rep(r) -> dict:
    return {"id": r["id"], "version": r["version"], "content": json.loads(r["content"]), "review": json.loads(r["review"]) if r["review"] else None,
            "status": r["status"], "created_at": r["created_at"], "final_at": r["final_at"], "meta": json.loads(r["meta"]) if r["meta"] else {}}


def get(con: sqlite3.Connection, rid: str) -> dict:
    r = _row(con, rid)
    w = workspace.get(con, r["workspace_id"])
    owner = next((e for e in w["team"]["experts"] if e["owner"]), None)
    return {"id": r["id"], "workspace": {"id": w["id"], "title": w["title"], "kind": "github" if workspace.data_module(con, w["id"]) == cards.MODULE else "generic"},
            "title": r["title"], "question": r["question"], "success": r["success"], "snapshot_day": r["snapshot_day"],
            "status": r["status"], "created_at": r["created_at"], "expert": owner,
            "materials": [{"id": m["id"], "kind": m["kind"], "ref": m["ref"], "title": m["title"],
                           "content": m["content"] if m["kind"] != "item" else None,
                           "item": json.loads(m["content"]) if m["kind"] == "item" else None,
                           "meta": json.loads(m["meta"]) if m["meta"] else {}, "created_at": m["created_at"]}
                          for m in con.execute("SELECT * FROM room_material WHERE room_id=? ORDER BY id", (rid,))],
            "messages": [_msg(m) for m in con.execute("SELECT * FROM room_message WHERE room_id=? ORDER BY id", (rid,))],
            "experiments": [_exp(e) for e in con.execute("SELECT * FROM experiment WHERE room_id=? ORDER BY id", (rid,))],
            "reports": [_rep(x) for x in con.execute("SELECT * FROM room_report WHERE room_id=? ORDER BY version DESC", (rid,))],
            "adoptions": [{"id": a["id"], "kind": a["kind"], "payload": json.loads(a["payload"]), "status": a["status"], "created_at": a["created_at"]}
                          for a in con.execute("SELECT * FROM room_adoption WHERE room_id=? ORDER BY id DESC", (rid,))],
            "busy": _lock(rid).locked()}


def archive(con: sqlite3.Connection, rid: str, archived: bool) -> dict:
    _row(con, rid)
    con.execute("UPDATE room SET status=?, updated_at=? WHERE id=?", ("archived" if archived else "open", db.now(), rid))
    con.commit()
    return get(con, rid)


def _touch(con, rid: str) -> None:
    con.execute("UPDATE room SET updated_at=? WHERE id=?", (db.now(), rid))


# ---------------------------------------------------------------- 材料

def search(con: sqlite3.Connection, rid: str, q: str, limit: int = 12) -> list[dict]:
    r = _row(con, rid)
    ds = room_tools.dataset(con, r["workspace_id"], r["snapshot_day"])
    ql = (q or "").strip().lower()
    rows = [x for x in ds["rows"].values() if not ql or ql in (x["title"] + " " + x["summary"]).lower()]
    rows.sort(key=lambda x: ((x["delta"] if x["delta"] is not None else -1e18), x["metric"] or 0), reverse=True)
    return [{"key": x["key"], "title": x["title"], "category": x["category_label"], "summary": _clip(x["summary"], 120)} for x in rows[:limit]]


def pin_item(con: sqlite3.Connection, rid: str, ref: str) -> dict:
    """钉入任务条目：冻结开室快照里的数据与当时的速读卡。"""
    r = _row(con, rid)
    ds = room_tools.dataset(con, r["workspace_id"], r["snapshot_day"])
    keys, _ = room_tools.resolve(ds, [ref])
    if not keys:
        raise RoomError(f"快照里没有「{ref}」")
    k = keys[0]
    if con.execute("SELECT 1 FROM room_material WHERE room_id=? AND kind='item' AND ref=?", (rid, k)).fetchone():
        return get(con, rid)
    row = dict(ds["rows"][k])
    card = None
    if ds["kind"] == "github":
        card = cards.card(config.load(), k)
    else:
        c = con.execute("SELECT c.card FROM item_card c JOIN item i ON i.id = c.item_id JOIN module_def m ON m.id = i.module_id "
                        "WHERE m.workspace_id=? AND i.key=? AND c.status='approved'", (r["workspace_id"], k)).fetchone()
        card = json.loads(c[0]) if c else None
    frozen = {"data": row, "card": card, "snapshot_day": ds["day"]}
    con.execute("INSERT INTO room_material(room_id, kind, ref, title, content, created_at) VALUES (?,?,?,?,?,?)",
                (rid, "item", k, row["title"], json.dumps(frozen, ensure_ascii=False), db.now()))
    _touch(con, rid)
    con.commit()
    return get(con, rid)


def add_text(con: sqlite3.Connection, rid: str, kind: str, title: str, content: str) -> dict:
    _row(con, rid)
    if kind not in ("upload", "note"):
        raise RoomError("材料类型只能是 upload 或 note")
    title = _clip(title, 120) or ("笔记" if kind == "note" else "上传文件")
    if kind == "upload" and not title.lower().endswith(UPLOAD_EXT):
        raise RoomError("只支持文本文件：" + "、".join(UPLOAD_EXT))
    if not content or not content.strip():
        raise RoomError("内容是空的")
    if len(content.encode("utf-8")) > MAX_UPLOAD:
        raise RoomError("文件超过 1 MB")
    con.execute("INSERT INTO room_material(room_id, kind, ref, title, content, created_at) VALUES (?,?,?,?,?,?)",
                (rid, kind, title if kind == "upload" else None, title, content, db.now()))
    _touch(con, rid)
    con.commit()
    return get(con, rid)


def remove_material(con: sqlite3.Connection, rid: str, mid: int) -> dict:
    con.execute("DELETE FROM room_material WHERE room_id=? AND id=?", (rid, mid))
    con.commit()
    return get(con, rid)


def _materials_text(con, rid: str, budget: int = 12000) -> str:
    out, used = [], 0
    for m in con.execute("SELECT * FROM room_material WHERE room_id=? ORDER BY id", (rid,)):
        if m["kind"] == "item":
            f = json.loads(m["content"])
            d, c = f["data"], f.get("card") or {}
            body = (f"{d['category_label']} | 指标 {room_tools._fmt(d['metric'])}" + (f"（较上期 {d['delta']:+,.0f}）" if d["delta"] is not None else "")
                    + (f" | 语言 {d['language']}" if d.get("language") else "") + (f" | 许可证 {d['license']}" if d.get("license") else "")
                    + (f"\n  速读卡：{c.get('tagline', '')}。{c.get('what', '')}" if c else f"\n  简介：{_clip(d['summary'], 300)}")
                    + ("\n  亮点：" + "；".join(c["highlights"][:4]) if c.get("highlights") else "")
                    + (f"\n  门槛：{c['caution']}" if c.get("caution") else ""))
        else:
            body = _clip(m["content"], 2500)
        text = f"[M{m['id']}] {m['kind']} · {m['title']}\n  {body}"
        if used + len(text) > budget:
            out.append(f"[M{m['id']}] {m['kind']} · {m['title']}（内容过长，已省略）")
            continue
        out.append(text)
        used += len(text)
    return "\n".join(out) or "(no materials pinned yet)"


def _experiments_text(con, rid: str) -> str:
    out = []
    for e in con.execute("SELECT * FROM experiment WHERE room_id=? ORDER BY id", (rid,)):
        res = json.loads(e["result"]) if e["result"] else {}
        out.append(f"[E{e['id']}] tier {e['tier']} · {e['title']} · {e['status']}" + (f"\n  result: {_clip(res.get('summary'), 800)}" if res.get("summary") else "")
                   + (f"\n  error: {_clip(res.get('error'), 300)}" if res.get("error") else ""))
    return "\n".join(out) or "(no experiments yet)"


# ---------------------------------------------------------------- 讨论

PLAN_SCHEMA = wire_schema(schemas.Plan)
REPLY_SCHEMA = wire_schema(schemas.RoomReply)

ROOM_SYSTEM = """<room_task>
You are the owner Domain Expert of this work task, in a private research room with the user. The room studies one question (see <room>). Work with the user toward a well-supported answer: clarify the question when it is vague, bring evidence, propose an experiment when the evidence is not enough, and say when the discussion has converged.
This room is isolated: nothing here reaches the task's daily briefings, group chat or the user's profile unless the user explicitly adopts it.
</room_task>

<evidence>
You may use only: <snapshot> (task data frozen on the room's snapshot day), <materials> (cite as [M<id>]), <experiments> results (cite as [E<id>]) and the conversation. Every number must come from these. Judgments beyond them must be labelled "领域知识：" with lower confidence. Never invent figures, sources or experiment results.
</evidence>

<experiments>
Propose at most one experiment per reply, only when it would materially change the answer. It runs only after the user approves it.
- Tier A (read-only analysis on the snapshot), set tool and params:
  - compare: params {"keys": [2–8 item names]}
  - series: params {"keys": [1–8 item names]}
  - filter: params {"category"?, "language"?, "min_metric"?, "min_delta"?, "created_after"? (YYYY-MM-DD), "keyword"?, "sort"? ("delta"|"metric"), "limit"? (≤30)}
  - category_stats: params {}
- Tier B (Python script in a sandbox): standard library only, no network, set code. The script runs in its own directory; input files are listed in <sandbox_inputs>. Write optional result.json as {"blocks": [...]} using the table / stats / list block types, and print a short plain-text summary.
Plan fields: title, hypothesis (what it tests), tier, tool+params (A) or code (B), data (which data or materials), steps, est_seconds, writes_files.
</experiments>

<reply>
Return {"blocks": [...], "experiment"?: {...}, "suggest_report": bool}. Blocks are interface components: text, cards, table, tags, kv, list, stats, callout, actions (see the group-chat format). Start with a short text block answering directly. Use actions for 1–3 natural follow-ups written as the user. Set suggest_report to true only when the question has been answered well enough to write up.
Write in Chinese; keep names, code and URLs as they are. Plain text only, no Markdown.
</reply>"""


def post_user(con: sqlite3.Connection, rid: str, text: str) -> dict:
    r = _row(con, rid)
    if r["status"] != "open":
        raise RoomError("研讨室已归档")
    text = (text or "").strip()
    if not text:
        raise RoomError("消息不能为空")
    if len(text) > 4000:
        raise RoomError("消息太长（最多 4000 字）")
    mid = con.execute("INSERT INTO room_message(room_id, at, sender, text) VALUES (?,?,?,?)", (rid, db.now(), "user", text)).lastrowid
    _touch(con, rid)
    con.commit()
    return _msg(con.execute("SELECT * FROM room_message WHERE id=?", (mid,)).fetchone())


def _prompt(con, rid: str, extra: str = "") -> str:
    r = _row(con, rid)
    try:
        snap = room_tools.overview(room_tools.dataset(con, r["workspace_id"], r["snapshot_day"]))
    except room_tools.ToolError as e:
        snap = str(e)
    msgs = [_msg(m) for m in con.execute("SELECT * FROM room_message WHERE room_id=? ORDER BY id DESC LIMIT ?", (rid, HISTORY_N))][::-1]
    conv = "\n".join(f"{'User' if m['sender'] == 'user' else 'Expert' if m['sender'] == 'expert' else 'System'}: {_clip(m['text'], 900)}" for m in msgs)
    inputs = sandbox.inputs_listing(con, rid)
    return (f"<room>\nTitle: {r['title']}\nQuestion: {r['question'] or '(not stated yet — clarify with the user)'}\n"
            f"Done when: {r['success'] or '(not stated)'}\nSnapshot day: {r['snapshot_day']}\n</room>\n\n"
            f"<snapshot>\n{snap}\n</snapshot>\n\n<materials>\n{_materials_text(con, rid)}\n</materials>\n\n"
            f"<experiments>\n{_experiments_text(con, rid)}\n</experiments>\n\n<sandbox_inputs>\n{inputs}\n</sandbox_inputs>\n\n"
            f"<conversation>\n{conv or '(empty)'}\n</conversation>\n\n<your_turn>\n{extra or 'Reply to the user.'}\n</your_turn>")


def _sanitize_plan(p) -> dict | None:
    if not isinstance(p, dict) or p.get("tier") not in ("A", "B"):
        return None
    out = {"title": _clip(p.get("title"), 80) or "试验", "hypothesis": _clip(p.get("hypothesis"), 400), "tier": p["tier"],
           "data": [_clip(x, 160) for x in (p.get("data") or [])[:6]], "steps": [_clip(x, 200) for x in (p.get("steps") or [])[:8]],
           "est_seconds": max(1, min(int(p.get("est_seconds") or 10), 120)), "writes_files": bool(p.get("writes_files"))}
    if p["tier"] == "A":
        if p.get("tool") not in room_tools.TOOLS:
            return None
        out["tool"] = p["tool"]
        out["params"] = p.get("params") if isinstance(p.get("params"), dict) else {}
    else:
        code = str(p.get("code") or "")
        if not code.strip() or len(code) > 20000:
            return None
        out["code"] = code
    return out


def expert_reply(con: sqlite3.Connection, rid: str, *, extra: str = "", purpose: str = "room", run=None) -> dict:
    """主责专家回答（可附试验方案）。成功时入库并返回 {message, experiment?}。"""
    r = _row(con, rid)
    lk = _lock(rid)
    if not lk.acquire(blocking=False):
        raise RoomError("专家正在回答，请稍候")
    try:
        res = call.ask(con, "expert", _prompt(con, rid, extra), output=schemas.RoomReply, system=ROOM_SYSTEM, purpose=purpose,
                       module=r["workspace_id"], max_tokens=3500, timeout=240, run=run, error=RoomError, fail="专家没有回答成功")
        blocks = genui.sanitize((res.data or {}).get("blocks"))
        if not blocks:
            raise RoomError("专家返回的组件全部无效")
        meta = {"model": res.model, "latency_ms": res.latency_ms, "suggest_report": bool((res.data or {}).get("suggest_report"))}
        mid = con.execute("INSERT INTO room_message(room_id, at, sender, text, blocks, meta) VALUES (?,?,?,?,?,?)",
                          (rid, db.now(), "expert", genui.blocks_text(blocks), json.dumps(blocks, ensure_ascii=False),
                           json.dumps(meta, ensure_ascii=False))).lastrowid
        exp = None
        plan = _sanitize_plan((res.data or {}).get("experiment"))
        if plan:
            eid = con.execute("INSERT INTO experiment(room_id, tier, title, plan, code, status, message_id, created_at) VALUES (?,?,?,?,?,?,?,?)",
                              (rid, plan["tier"], plan["title"], json.dumps({k: v for k, v in plan.items() if k != "code"}, ensure_ascii=False),
                               plan.get("code"), "proposed", mid, db.now())).lastrowid
            exp = _exp(con.execute("SELECT * FROM experiment WHERE id=?", (eid,)).fetchone())
        _touch(con, rid)
        con.commit()
        return {"message": _msg(con.execute("SELECT * FROM room_message WHERE id=?", (mid,)).fetchone()), "experiment": exp}
    finally:
        lk.release()


# ---------------------------------------------------------------- 试验

def decide(con: sqlite3.Connection, rid: str, eid: int, approve: bool, feedback: str = "", *, run=None) -> dict:
    """批准 → 运行并让专家解读；拒绝 → 记录；附意见 → 交给专家修改方案。"""
    r = _row(con, rid)
    e = con.execute("SELECT * FROM experiment WHERE id=? AND room_id=?", (eid, rid)).fetchone()
    if e is None:
        raise RoomError("没有这个试验")
    if e["status"] != "proposed":
        raise RoomError("这个试验已经处理过了")
    now = db.now()
    if not approve:
        con.execute("UPDATE experiment SET status='rejected', decided_at=? WHERE id=?", (now, eid))
        if feedback.strip():
            con.execute("INSERT INTO room_message(room_id, at, sender, text) VALUES (?,?,?,?)",
                        (rid, now, "user", f"对试验 E{eid}「{e['title']}」的修改意见：{feedback.strip()[:1000]}"))
        con.commit()
        out = {"experiment": _exp(con.execute("SELECT * FROM experiment WHERE id=?", (eid,)).fetchone()), "reply": None}
        if feedback.strip():
            out["reply"] = expert_reply(con, rid, extra=f"The user rejected experiment E{eid} with feedback (last user message). Revise it: reply briefly and propose a revised experiment.", run=run)
        return out
    con.execute("UPDATE experiment SET status='running', decided_at=? WHERE id=?", (now, eid))
    con.commit()
    plan = json.loads(e["plan"])
    try:
        if e["tier"] == "A":
            res = room_tools.run(con, r["workspace_id"], r["snapshot_day"], plan["tool"], plan.get("params") or {})
        else:
            res = sandbox.run(con, rid, eid, e["code"] or "")
        status = "done" if not res.get("error") else "failed"
    except (room_tools.ToolError, RoomError, RuntimeError, OSError) as err:      # RuntimeError 含 sandbox.SandboxError
        res, status = {"blocks": [], "summary": "", "error": str(err)}, "failed"
    con.execute("UPDATE experiment SET status=?, result=?, finished_at=? WHERE id=?",
                (status, json.dumps(res, ensure_ascii=False), db.now(), eid))
    body = res.get("blocks") or []
    head = [{"type": "callout", "tone": "success" if status == "done" else "warn", "title": f"试验 E{eid} {'完成' if status == 'done' else '失败'}：{e['title']}",
             "text": _clip(res.get("error") or res.get("summary"), 600)}]
    con.execute("INSERT INTO room_message(room_id, at, sender, text, blocks, meta) VALUES (?,?,?,?,?,?)",
                (rid, db.now(), "system", genui.blocks_text(head + body), json.dumps(genui.sanitize(head + body), ensure_ascii=False),
                 json.dumps({"experiment": eid}, ensure_ascii=False)))
    _touch(con, rid)
    con.commit()
    out = {"experiment": _exp(con.execute("SELECT * FROM experiment WHERE id=?", (eid,)).fetchone()), "reply": None}
    try:
        out["reply"] = expert_reply(con, rid, purpose="room_interpret",
                                    extra=f"Experiment E{eid} has finished (see <experiments> and the last system message). Interpret the result for the user: what it shows, how it changes the answer, its limits. Propose a follow-up experiment only if clearly needed.", run=run)
    except RoomError as err:
        out["reply_error"] = str(err)
    return out


# ---------------------------------------------------------------- 报告

REPORT_SCHEMA = wire_schema(schemas.Report)
REPORT_SYSTEM = """<report_task>
Write the research report for this room from the question, materials, experiments and conversation. Only state what the discussion and experiments support; cite evidence as [M<id>] (materials), [E<id>] (experiments) or snapshot figures. Label anything beyond that as 领域知识. Output JSON only, in Chinese.
</report_task>
<fields>
title; question (the question actually studied); summary (3–5 sentences, conclusion first); background; method (how the question was studied); experiments (each run experiment: id, title, finding); findings (1–8 claims, each with evidence and confidence 高/中/低); conclusion; limitations; next_steps.
</fields>"""
REVIEW_SYSTEM = """<report_review_task>
Check each finding in <report> against the room's materials, experiment results and snapshot figures. A finding fails if a number or claim is not supported by its evidence, the evidence cites something that does not exist, or the confidence overstates the support. Output JSON only.
</report_review_task>
<fields>verdicts: one per finding — index (0-based), ok, issues (short Chinese notes); overall: one Chinese sentence.</fields>"""
REVIEW_SCHEMA = wire_schema(schemas.ReportReview)


def write_report(con: sqlite3.Connection, rid: str, *, run=None) -> dict:
    """专家起草 → 审校核对 → 保存为新版本（reviewed）。"""
    r = _row(con, rid)
    if not con.execute("SELECT 1 FROM room_message WHERE room_id=? AND sender='expert' LIMIT 1", (rid,)).fetchone():
        raise RoomError("还没有讨论内容，先和专家聊几轮再出报告")
    lk = _lock(rid)
    if not lk.acquire(blocking=False):
        raise RoomError("专家正在忙，请稍候")
    try:
        ctx = _prompt(con, rid, "Write the report now.")
        res = call.ask(con, "expert", ctx, output=schemas.Report, system=REPORT_SYSTEM, purpose="room_report", module=r["workspace_id"],
                       max_tokens=4000, timeout=300, run=run, error=RoomError, fail="报告没有写成")
        content = res.data
        review = None
        try:                                                     # 审校失败不影响报告保存（标为草稿）
            review = call.ask(con, "reviewer", ctx.replace("<your_turn>\nWrite the report now.", "<report>\n" + json.dumps(content, ensure_ascii=False) + "\n</report>\n\n<your_turn>\nReview the report."),
                              output=schemas.ReportReview, system=REVIEW_SYSTEM, purpose="room_report_review", module=r["workspace_id"],
                              max_tokens=2000, timeout=240, run=run).data
        except call.LLMError:
            review = None
        v = (con.execute("SELECT max(version) FROM room_report WHERE room_id=?", (rid,)).fetchone()[0] or 0) + 1
        con.execute("INSERT INTO room_report(room_id, version, content, review, status, meta, created_at) VALUES (?,?,?,?,?,?,?)",
                    (rid, v, json.dumps(content, ensure_ascii=False), json.dumps(review, ensure_ascii=False) if review else None,
                     "reviewed" if review else "draft", json.dumps({"model": res.model}, ensure_ascii=False), db.now()))
        _touch(con, rid)
        con.commit()
        return _rep(con.execute("SELECT * FROM room_report WHERE room_id=? AND version=?", (rid, v)).fetchone())
    finally:
        lk.release()


def finalize(con: sqlite3.Connection, rid: str, rep_id: int) -> dict:
    row = con.execute("SELECT * FROM room_report WHERE id=? AND room_id=?", (rep_id, rid)).fetchone()
    if row is None:
        raise RoomError("没有这份报告")
    con.execute("UPDATE room_report SET status='final', final_at=? WHERE id=?", (db.now(), rep_id))
    con.commit()
    return _rep(con.execute("SELECT * FROM room_report WHERE id=?", (rep_id,)).fetchone())


def report_markdown(con: sqlite3.Connection, rid: str, rep_id: int) -> str:
    r = _row(con, rid)
    row = con.execute("SELECT * FROM room_report WHERE id=? AND room_id=?", (rep_id, rid)).fetchone()
    if row is None:
        raise RoomError("没有这份报告")
    c, rv = json.loads(row["content"]), json.loads(row["review"]) if row["review"] else None
    bad = {v["index"]: v for v in (rv or {}).get("verdicts", []) if not v.get("ok")}
    lines = [f"# {c['title']}", "", f"> 研讨室「{r['title']}」 · 第 {row['version']} 版 · {'定稿' if row['status'] == 'final' else '草稿'} · 数据快照 {r['snapshot_day']}", "",
             "## 问题", c["question"], "", "## 摘要", c["summary"], "", "## 背景", c["background"], "", "## 方法", c["method"], ""]
    if c.get("experiments"):
        lines += ["## 试验", ""] + [f"- E{x['id']} {x['title']}：{x['finding']}" for x in c["experiments"]] + [""]
    lines += ["## 发现", ""]
    for i, f in enumerate(c["findings"]):
        lines.append(f"{i + 1}. {f['claim']}（置信度：{f['confidence']}）" + ("  ⚠ 审校：" + "；".join(bad[i]["issues"]) if i in bad else ""))
        lines.append(f"   依据：{'；'.join(f['evidence'])}")
    lines += ["", "## 结论", c["conclusion"], "", "## 局限", ""] + [f"- {x}" for x in c["limitations"]] + ["", "## 下一步", ""] + [f"- {x}" for x in c["next_steps"]]
    if rv:
        lines += ["", "## 审校意见", rv.get("overall", "")]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 采纳（流出研讨室，需要用户逐条点击）

def adopt(con: sqlite3.Connection, rid: str, kind: str, text: str = "", ref: str = "", source: dict | None = None) -> dict:
    r = _row(con, rid)
    source = dict(source or {}, room=rid, room_title=r["title"], at=db.now())
    if kind == "memory":
        text = _clip(text, 1000)
        if not text:
            raise RoomError("要采纳为专家记忆的内容是空的")
        payload, status = {"text": text, "source": source}, "candidate"          # 第 3 阶段写入专家记忆
    elif kind == "watchlist":
        m = con.execute("SELECT * FROM room_material WHERE room_id=? AND kind='item' AND ref=?", (rid, ref)).fetchone()
        if m is None:
            raise RoomError("只能把钉入研讨室的条目加入关注列表")
        cur = profile.get_layer(con, "task", r["workspace_id"]).get("watchlist") or []
        if ref not in cur:
            profile.save_layer(con, "task", r["workspace_id"], {"watchlist": (cur + [ref])[-30:]}, source=f"room:{rid}")
        payload, status = {"ref": ref, "title": m["title"], "source": source}, "applied"
    elif kind == "publish":
        raise RoomError("报告发布到任务的规则还没定，暂不开放")
    else:
        raise RoomError("采纳类型只能是 memory 或 watchlist")
    con.execute("INSERT INTO room_adoption(room_id, kind, payload, status, created_at) VALUES (?,?,?,?,?)",
                (rid, kind, json.dumps(payload, ensure_ascii=False), status, db.now()))
    _touch(con, rid)
    con.commit()
    db.event(con, "room.adopt", r["workspace_id"], room=rid, adopt=kind)
    return get(con, rid)
