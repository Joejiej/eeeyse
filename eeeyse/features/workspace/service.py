"""工作任务：一个主题 + 一组数据来源 + 一支团队（规格 §11）。

- 团队固定编制：主管、数据管理、分析、编辑、审校 + 1 位主责领域专家；架构师、运维是共享支持角色。
- 领域专家是独立实体，可被多个任务复用（RAG 记忆与技能跨任务累积）。
- 新建任务：固定问卷采集需求 → 主管撰写任务说明书 → 用户确认（可要求修改）→ 挂接专家、写入任务画像 → 组建中 / 等待数据。
- 说明书里的数据需求声明只描述「需要什么数据」，采集实现由数据获取一侧负责。
"""
from __future__ import annotations

import json
import re
import secrets
import sqlite3

from eeeyse.core import db, jobs
from eeeyse.llm import settings
from eeeyse.core import events
from eeeyse.features import profile
from eeeyse.core.outputs import wire_schema
from eeeyse.features.workspace import schemas
from eeeyse.llm import call

MAIN = "github-ai"
STATUS = {
    "intake": "需求中", "charter": "说明书待确认", "building": "组建中", "waiting_data": "等待数据",
    "trial": "试跑", "active": "运行中", "paused": "暂停", "archived": "已归档",
}
STEPS = [("intake", "需求采集"), ("charter", "任务说明书"), ("building", "组建团队"),
         ("waiting_data", "接入数据"), ("trial", "试跑"), ("active", "运行")]
STAFF = ["concierge", "steward", "analyst", "editor", "reviewer"]
SUPPORT = ["architect", "operator"]
ROLE_NAME = {r[0]: r[1] for r in settings.ROLES}
MAX_ACTIVE_DRAFTS = 5


class WorkspaceError(ValueError):
    pass


# ---------------------------------------------------------------- 需求问卷（固定模板）

INTAKE = [
    {"id": "topic", "label": "主题", "title": "这个工作任务围绕什么主题？", "mode": "text", "required": True,
     "why": "主管据此确定主题边界，以及需要什么样的领域专家。",
     "hint": "例如：企业知识库 RAG 方案选型；国内大模型政策与合规动态"},
    {"id": "purpose", "label": "目的", "title": "你希望这个任务主要帮你做什么？", "mode": "multi", "required": True,
     "options": ["技术选型 / 决策", "跟进行业动态", "学习新领域", "找可用的工具或项目", "竞品与市场观察", "写作 / 分享素材"]},
    {"id": "objects", "label": "关注的信息", "title": "主要关注哪类信息？", "mode": "multi", "required": True,
     "why": "决定团队要跟踪的对象和需要的数据。",
     "options": ["开源项目", "论文", "产品与版本发布", "公司与融资", "政策与标准", "技术博客与文章", "社区讨论"]},
    {"id": "focus", "label": "重点方向", "title": "重点关注哪些方向或关键词？", "mode": "text_list", "required": True,
     "hint": "多个用逗号分隔，例如：向量数据库，重排序，RAG 评估"},
    {"id": "exclude", "label": "不看", "title": "有哪些不想看的？", "mode": "text_list", "required": False,
     "hint": "多个用逗号分隔，例如：营销软文，入门教程"},
    {"id": "sources", "label": "已知来源", "title": "你已经知道哪些信息来源？", "mode": "text_list", "required": False,
     "why": "会原样写进数据需求声明，供数据获取一侧参考。", "hint": "网站、仓库、账号、RSS 等，多个用逗号分隔"},
    {"id": "frequency", "label": "频率", "title": "多久看一次？", "mode": "single", "required": True,
     "options": ["每天", "每周几次", "每周", "有重大变化时"]},
    {"id": "depth", "label": "深度", "title": "需要多深？", "mode": "single", "required": True, "options": ["概览", "适中", "深入"]},
    {"id": "success", "label": "怎样算有用", "title": "看完之后，你希望能做什么？", "mode": "text", "required": True,
     "why": "这是判断这个任务是否有用的标准。", "hint": "例如：每周能确定一个值得试用的方案，并知道为什么"},
]
INTAKE_BY_ID = {q["id"]: q for q in INTAKE}


def _split(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"[,，、;；\n]", text or "") if x.strip()]


def normalize_intake(answers: dict) -> dict:
    """前端答案 {id: {choices, other, text}} → {id: str | list}；校验必答题。"""
    if not isinstance(answers, dict):
        raise WorkspaceError("答案格式不对")
    out, missing = {}, []
    for q in INTAKE:
        a = answers.get(q["id"]) or {}
        if not isinstance(a, dict):
            a = {"text": str(a)}
        text = str(a.get("text") or "").strip()[:300]
        choices = [str(c)[:40] for c in (a.get("choices") or []) if str(c).strip()][:8]
        other = _split(str(a.get("other") or ""))[:5]
        if q["mode"] == "text":
            v = text
        elif q["mode"] == "text_list":
            v = _split(text)[:12]
        elif q["mode"] == "single":
            v = (choices[:1] or other[:1] or [""])[0]
        else:
            v = list(dict.fromkeys(choices + other))[:10]
        if q["required"] and not v:
            missing.append(q["label"])
        out[q["id"]] = v
    if missing:
        raise WorkspaceError("还有必答题没有回答：" + "、".join(missing))
    return out


def intake_text(intake: dict) -> str:
    lines = []
    for q in INTAKE:
        v = intake.get(q["id"])
        if v:
            lines.append(f"- {q['label']}（{q['title']}）：{'、'.join(v) if isinstance(v, list) else v}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 任务说明书

_S = {"type": "string"}
CHARTER_SCHEMA = wire_schema(schemas.Charter)

CHARTER_SYSTEM = """<charter_task>
You are the Concierge of a new eeeyse work task. A work task is one topic, its data sources and a dedicated team that you lead. The user has just answered the fixed intake questionnaire (in <intake>). Write the task charter — the document your whole team will work from every day. The user will review it, may ask you to revise it, and must confirm it before the team is assembled.
</charter_task>

<team>
The team is fixed: Concierge (you), Steward, Analyst, Editor, Reviewer, plus exactly one owner Domain Expert. The Architect and Operator are shared support roles. Do not propose other roles.
</team>

<charter_fields>
- name: a short, specific Chinese name for the task (at most 12 characters), e.g. "RAG 选型跟踪".
- summary: one sentence positioning the task.
- goal: what the user will achieve with it, tied to their stated purpose and success criterion.
- uses: concrete situations where the user will use the output.
- scope_in / scope_out: refined from the user's focus and exclusions. Do not invent preferences the intake and profile do not support; if you had to assume something, ask about it in open_questions.
- entities: 1–4 kinds of objects the team tracks (e.g. 开源仓库, 论文, 产品发布, 政策文件), each with a one-line description.
- data_needs: a requirement declaration for the data acquisition side, one item per entity: which fields the team needs and how often. Copy any sources the user listed into notes verbatim. Describe needs only; do not design crawling, scraping or collection methods — collection is owned by the data acquisition side.
- report: cadence matching the user's frequency, depth from the intake, and 3–6 sections the task's daily page should contain.
- success: 1–3 checkable criteria derived from the user's answer to "看完之后，你希望能做什么".
- expert: read <existing_experts>. Reuse an existing expert (mode "reuse", expert_id = its id) when its domain substantially covers this topic — its RAG domain memory and evolved skills carry over — and say why. Otherwise propose hiring (mode "hire"): title, domain boundary, why, and 3–5 responsibilities. Never invent an expert_id.
- risks: realistic risks such as data availability, noisy sources or a scope that is too broad.
- open_questions: at most 3 short questions you need the user to confirm.
</charter_fields>

<language>
Write all content in Chinese; keep proper nouns, product names and field names as they are.
</language>"""


def _now() -> str:
    return db.now()


def _row(con, wid: str) -> sqlite3.Row:
    r = con.execute("SELECT * FROM workspace WHERE id=?", (wid,)).fetchone()
    if r is None:
        raise WorkspaceError(f"没有工作任务 {wid}")
    return r


def exists(con: sqlite3.Connection, wid: str | None) -> bool:
    return bool(wid) and con.execute("SELECT 1 FROM workspace WHERE id=?", (wid,)).fetchone() is not None


def experts(con: sqlite3.Connection) -> list[dict]:
    out = []
    for r in con.execute("SELECT * FROM expert WHERE status != 'archived' ORDER BY created_at, id"):
        serves = [x[0] for x in con.execute(
            "SELECT w.title FROM workspace_expert we JOIN workspace w ON w.id = we.workspace_id "
            "WHERE we.expert_id=? AND w.status != 'archived' ORDER BY w.created_at", (r["id"],))]
        out.append({"id": r["id"], "name": r["name"], "domain": r["domain"], "status": r["status"],
                    "harness": r["harness"], "skills": json.loads(r["skills"] or "[]"), "serves": serves,
                    "job": json.loads(r["job"]) if r["job"] else {}})
    return out


def data_module(con: sqlite3.Connection, wid: str) -> str | None:
    r = con.execute("SELECT module FROM workspace_module WHERE workspace_id=? ORDER BY module LIMIT 1", (wid,)).fetchone()
    return r["module"] if r else None


def has_data(con: sqlite3.Connection, wid: str) -> bool:
    """任务是否已有数据：挂接了 GitHub 数据模块，或通用数据层里有通过校验的批次。"""
    if data_module(con, wid):
        return True
    return con.execute("SELECT 1 FROM batch b JOIN data_request q ON q.id = b.request_id WHERE q.workspace_id=? "
                       "AND b.status='accepted' LIMIT 1", (wid,)).fetchone() is not None


def expert_persona(con: sqlite3.Connection, wid: str | None) -> str:
    """该任务主责专家的人设（新聘专家定稿时生成），领域专家调用时注入。"""
    if not wid:
        return ""
    r = con.execute("SELECT e.name, e.job FROM workspace_expert we JOIN expert e ON e.id = we.expert_id "
                    "WHERE we.workspace_id=? AND we.is_owner=1", (wid,)).fetchone()
    if not r or not r["job"]:
        return ""
    job = json.loads(r["job"])
    if not job.get("persona"):
        return ""
    skills = json.loads(con.execute("SELECT skills FROM expert e JOIN workspace_expert we ON we.expert_id = e.id "
                                    "WHERE we.workspace_id=? AND we.is_owner=1", (wid,)).fetchone()["skills"] or "[]")
    extra = ("\nYour skills: " + "; ".join(f"{k['name']} — {k['desc']}" for k in skills)) if skills else ""
    return f"<expert_persona name=\"{r['name']}\">\n{job['persona']}{extra}\n</expert_persona>"


def _data_status(con, module: str | None) -> dict | None:
    if not module:
        return None
    r = con.execute("SELECT max(day) AS last, count(*) AS n FROM snapshot WHERE module=?", (module,)).fetchone()
    return {"module": module, "last_day": r["last"], "snapshots": r["n"]}


def _headline(con, wid: str) -> dict | None:
    r = con.execute("SELECT at, snapshot_day, data FROM home_page WHERE module=? ORDER BY id DESC LIMIT 1", (wid,)).fetchone()
    if not r:
        return None
    return {"headline": json.loads(r["data"]).get("headline"), "snapshot_day": r["snapshot_day"], "at": r["at"]}


def _team(con, wid: str) -> dict:
    exp = [dict(e, owner=bool(e["is_owner"])) for e in (dict(x) for x in con.execute(
        "SELECT e.id, e.name, e.domain, e.status, we.is_owner FROM workspace_expert we JOIN expert e ON e.id = we.expert_id "
        "WHERE we.workspace_id=? ORDER BY we.is_owner DESC", (wid,)))]
    for e in exp:
        e.pop("is_owner", None)
    return {"staff": [{"id": r, "name": ROLE_NAME[r]} for r in STAFF], "experts": exp,
            "support": [{"id": r, "name": ROLE_NAME[r]} for r in SUPPORT]}


def _view(con, r: sqlite3.Row, full: bool = False) -> dict:
    st = r["status"]
    idx = next((i for i, (s, _) in enumerate(STEPS) if s == st), None)
    mod = data_module(con, r["id"])
    v = {"id": r["id"], "title": r["title"], "summary": r["summary"], "status": st, "status_label": STATUS.get(st, st),
         "main": r["id"] == MAIN, "created_at": r["created_at"], "updated_at": r["updated_at"],
         "step": idx, "team": _team(con, r["id"]), "data": _data_status(con, mod), "today": _headline(con, r["id"]),
         "build": _build(con, r["id"]),
         "messages": con.execute("SELECT count(*) FROM chat_message m JOIN chat_thread t ON t.id = m.thread_id "
                                 "WHERE t.workspace_id=?", (r["id"],)).fetchone()[0]}
    if full:
        v["charter"] = json.loads(r["charter"]) if r["charter"] else None
        v["intake"] = json.loads(r["intake"]) if r["intake"] else None
        v["intake_text"] = intake_text(v["intake"]) if v["intake"] else ""
        v["steps"] = [{"id": s, "label": label} for s, label in STEPS]
        v["prev_status"] = r["prev_status"]
        v["drafting"] = jobs.busy("charter:" + r["id"])
    return v


# 视图扩展：别的模块（如自动构建的进度）由组装层登记，工作任务不依赖它们
_view_ext: dict[str, object] = {}


def register_view_extension(name: str, fn) -> None:
    """fn(con, wid) -> 任意 JSON；结果放在工作任务视图的 name 字段。"""
    _view_ext[name] = fn


def _build(con, wid: str) -> dict | None:
    fn = _view_ext.get("build")
    return fn(con, wid) if fn else None


def list_all(con: sqlite3.Connection, archived: bool = False) -> list[dict]:
    rows = con.execute("SELECT * FROM workspace WHERE (status = 'archived') = ? "
                       "ORDER BY (id = ?) DESC, created_at DESC", (1 if archived else 0, MAIN)).fetchall()
    return [_view(con, r) for r in rows]


def get(con: sqlite3.Connection, wid: str) -> dict:
    return _view(con, _row(con, wid), full=True)


def create(con: sqlite3.Connection, answers: dict) -> dict:
    intake = normalize_intake(answers)
    drafts = con.execute("SELECT count(*) FROM workspace WHERE status IN ('intake', 'charter')").fetchone()[0]
    if drafts >= MAX_ACTIVE_DRAFTS:
        raise WorkspaceError(f"已有 {drafts} 个未确认的任务草稿，请先确认或删除一些")
    wid = "w-" + secrets.token_hex(3)
    now = _now()
    con.execute("INSERT INTO workspace(id, title, summary, status, intake, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (wid, intake["topic"][:24], "", "intake", json.dumps(intake, ensure_ascii=False), now, now))
    con.commit()
    db.event(con, "workspace.created", wid)
    return get(con, wid)


# ---------------------------------------------------------------- 主管撰写说明书



def _clip(v, n: int) -> str:
    s = str(v or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def _clips(v, n_items: int, n: int = 120) -> list[str]:
    return [x for x in (_clip(i, n) for i in (v if isinstance(v, list) else [])) if x][:n_items]


def sanitize_charter(data: dict, known_experts: set[str]) -> dict:
    ex = data.get("expert") or {}
    mode = ex.get("mode") if ex.get("mode") in ("reuse", "hire") else "hire"
    eid = str(ex.get("expert_id") or "").strip()
    if mode == "reuse" and eid not in known_experts:
        mode, eid = "hire", ""                       # 不存在的专家 → 改为新聘
    rep = data.get("report") or {}
    return {
        "name": _clip(data.get("name"), 24), "summary": _clip(data.get("summary"), 120), "goal": _clip(data.get("goal"), 400),
        "uses": _clips(data.get("uses"), 6), "scope_in": _clips(data.get("scope_in"), 10), "scope_out": _clips(data.get("scope_out"), 8),
        "entities": [{"name": _clip(e.get("name"), 30), "description": _clip(e.get("description"), 160)}
                     for e in (data.get("entities") or [])[:5] if isinstance(e, dict) and e.get("name")],
        "data_needs": [{"entity": _clip(d.get("entity"), 30), "fields": _clips(d.get("fields"), 16, 40),
                        "frequency": _clip(d.get("frequency"), 30), "notes": _clip(d.get("notes"), 300)}
                       for d in (data.get("data_needs") or [])[:6] if isinstance(d, dict) and d.get("entity")],
        "report": {"cadence": _clip(rep.get("cadence"), 40),
                   "depth": rep.get("depth") if rep.get("depth") in ("概览", "适中", "深入") else "适中",
                   "sections": _clips(rep.get("sections"), 6, 30)},
        "success": _clips(data.get("success"), 4, 200),
        "expert": {"mode": mode, "expert_id": eid if mode == "reuse" else "", "title": _clip(ex.get("title"), 30),
                   "domain": _clip(ex.get("domain"), 120), "why": _clip(ex.get("why"), 300),
                   "responsibilities": _clips(ex.get("responsibilities"), 5, 80)},
        "risks": _clips(data.get("risks"), 5, 160), "open_questions": _clips(data.get("open_questions"), 3, 160),
    }


def charter_prompt(con: sqlite3.Connection, wid: str, feedback: str = "") -> str:
    r = _row(con, wid)
    intake = json.loads(r["intake"] or "{}")
    ex = experts(con)
    roster = "\n".join(f"- id={e['id']} | {e['name']} | 领域：{e['domain']} | 状态：{e['status']} | 服务的任务："
                       f"{'、'.join(e['serves']) or '无'}" for e in ex) or "(none yet)"
    parts = ["<intake>\n" + intake_text(intake) + "\n</intake>", "<existing_experts>\n" + roster + "\n</existing_experts>"]
    if feedback and r["charter"]:
        parts.append("<previous_charter>\n" + r["charter"] + "\n</previous_charter>")
        parts.append("<user_feedback>\n" + feedback.strip()[:1000] + "\n</user_feedback>\n"
                     "Revise the previous charter according to the user's feedback; keep what they did not ask to change.")
    parts.append("<your_turn>\nWrite the charter now.\n</your_turn>")
    return "\n\n".join(parts)


def draft_charter(con: sqlite3.Connection, wid: str, feedback: str = "", *, run=None) -> dict:
    r = _row(con, wid)
    if r["status"] not in ("intake", "charter"):
        raise WorkspaceError("说明书已确认，不能再由主管重写")
    if feedback and not r["charter"]:
        raise WorkspaceError("还没有说明书可以修改")
    lk = jobs.lock("charter:" + wid)
    if not lk.acquire(blocking=False):
        raise WorkspaceError("主管正在撰写这份说明书，请稍候")
    try:
        res = call.ask(con, "concierge", charter_prompt(con, wid, feedback), output=schemas.Charter, system=CHARTER_SYSTEM,
                       purpose="charter", module=wid, max_tokens=2600, timeout=180, run=run, error=WorkspaceError,
                       fail="主管没有写成说明书")
        ch = sanitize_charter(res.data, {e["id"] for e in experts(con)})
        ch["drafted_at"], ch["model"] = _now(), res.model
        con.execute("UPDATE workspace SET charter=?, title=?, summary=?, status='charter', updated_at=? WHERE id=?",
                    (json.dumps(ch, ensure_ascii=False), ch["name"] or r["title"], ch["summary"], _now(), wid))
        con.commit()
        db.event(con, "workspace.charter", wid, revised=bool(feedback))
        return get(con, wid)
    finally:
        lk.release()


# ---------------------------------------------------------------- 确认说明书 → 组建团队

def _new_expert_id(con) -> str:
    base = "x-" + secrets.token_hex(3)
    while con.execute("SELECT 1 FROM expert WHERE id=?", (base,)).fetchone():
        base = "x-" + secrets.token_hex(3)
    return base


def confirm(con: sqlite3.Connection, wid: str, expert: dict | None = None, name: str | None = None) -> dict:
    r = _row(con, wid)
    if r["status"] != "charter" or not r["charter"]:
        raise WorkspaceError("只有待确认的说明书可以确认")
    ch = json.loads(r["charter"])
    if name and name.strip():
        ch["name"] = _clip(name, 24)
    ex = dict(ch["expert"])
    if expert:                                                     # 用户改了专家安排
        mode = expert.get("mode")
        if mode == "reuse":
            eid = str(expert.get("expert_id") or "")
            if not con.execute("SELECT 1 FROM expert WHERE id=? AND status != 'archived'", (eid,)).fetchone():
                raise WorkspaceError("要复用的专家不存在")
            ex.update(mode="reuse", expert_id=eid)
        elif mode == "hire":
            ex.update(mode="hire", expert_id="")
        else:
            raise WorkspaceError("专家安排只能是 reuse 或 hire")
    now = _now()
    status = "building"                       # 之后由编排器自动推进（autopilot）
    if ex["mode"] == "reuse":
        eid = ex["expert_id"]
        e = con.execute("SELECT name, domain FROM expert WHERE id=?", (eid,)).fetchone()
        ex.update(title=e["name"], domain=e["domain"])
    else:
        eid = _new_expert_id(con)
        con.execute("INSERT INTO expert(id, name, domain, job, memory_ns, status, created_at) VALUES (?,?,?,?,?,?,?)",
                    (eid, ex.get("title") or (ch["name"] + "专家"), ex.get("domain") or ch["name"],
                     json.dumps({"responsibilities": ex.get("responsibilities", []), "why": ex.get("why", ""),
                                 "hired_for": wid}, ensure_ascii=False), eid, "pending_hire", now))
        ex["expert_id"] = eid
    con.execute("DELETE FROM workspace_expert WHERE workspace_id=?", (wid,))
    con.execute("INSERT INTO workspace_expert VALUES (?,?,1,?)", (wid, eid, now))
    ch["expert"], ch["confirmed_at"] = ex, now
    con.execute("UPDATE workspace SET charter=?, title=?, summary=?, status=?, updated_at=? WHERE id=?",
                (json.dumps(ch, ensure_ascii=False), ch["name"], ch["summary"], status, now, wid))
    con.commit()
    intake = json.loads(r["intake"] or "{}")
    profile.save_layer(con, "task", wid, {
        "goal": ch.get("goal") or intake.get("success"), "scenarios": (intake.get("purpose") or [])[:8],
        "depth": intake.get("depth") or None, "focus": (ch.get("scope_in") or intake.get("focus") or [])[:8],
        "exclude": (ch.get("scope_out") or intake.get("exclude") or [])[:8] or None,
    }, source="intake")
    db.event(con, "workspace.confirmed", wid, expert=eid, expert_mode=ex["mode"])
    con.commit()
    events.publish(events.WORKSPACE_CONFIRMED, wid, con=con, expert=eid)
    return get(con, wid)


def archive(con: sqlite3.Connection, wid: str, archived: bool) -> dict:
    r = _row(con, wid)
    if archived and r["status"] != "archived":
        con.execute("UPDATE workspace SET prev_status=status, status='archived', updated_at=? WHERE id=?", (_now(), wid))
    elif not archived and r["status"] == "archived":
        con.execute("UPDATE workspace SET status=COALESCE(prev_status, 'building'), prev_status=NULL, updated_at=? WHERE id=?",
                    (_now(), wid))
    con.commit()
    db.event(con, "workspace.archived" if archived else "workspace.restored", wid)
    return get(con, wid)


def delete_draft(con: sqlite3.Connection, wid: str) -> None:
    r = _row(con, wid)
    if r["status"] not in ("intake", "charter"):
        raise WorkspaceError("只有未确认的任务草稿可以删除；已组建的任务请归档")
    for t in con.execute("SELECT id FROM chat_thread WHERE workspace_id=?", (wid,)).fetchall():
        con.execute("DELETE FROM chat_message WHERE thread_id=?", (t["id"],))
    con.execute("DELETE FROM chat_thread WHERE workspace_id=?", (wid,))
    con.execute("DELETE FROM workspace WHERE id=?", (wid,))
    con.commit()
    db.event(con, "workspace.deleted", wid)


# ---------------------------------------------------------------- 给团队成员的任务上下文

def context_block(con: sqlite3.Connection, wid: str | None) -> str:
    """注入角色提示词的 <work_task>：团队成员按这份说明书工作。"""
    if not wid:
        return ""
    r = con.execute("SELECT * FROM workspace WHERE id=?", (wid,)).fetchone()
    if r is None:
        return ""
    ch = json.loads(r["charter"]) if r["charter"] else {}
    team = _team(con, wid)
    owner = next((e for e in team["experts"] if e["owner"]), None)
    lines = [f"- name: {r['title']}", f"- status: {r['status']} ({STATUS.get(r['status'], '')})"]
    for key, label in (("summary", "positioning"), ("goal", "goal")):
        if ch.get(key):
            lines.append(f"- {label}: {ch[key]}")
    for key, label in (("uses", "uses"), ("scope_in", "in_scope"), ("scope_out", "out_of_scope"), ("success", "success_criteria")):
        if ch.get(key):
            lines.append(f"- {label}: " + "；".join(ch[key]))
    if ch.get("entities"):
        lines.append("- tracked_entities: " + "；".join(f"{e['name']}（{e['description']}）" for e in ch["entities"]))
    if ch.get("report"):
        rp = ch["report"]
        lines.append(f"- report: cadence {rp.get('cadence')}; depth {rp.get('depth')}; sections " + "、".join(rp.get("sections") or []))
    lines.append("- team: " + "、".join(s["name"] for s in team["staff"])
                 + (f"; owner domain expert: {owner['name']} ({owner['domain']}"
                    + (", hiring not yet completed" if owner["status"] == "pending_hire" else "") + ")" if owner else ""))
    if not has_data(con, wid):
        lines.append("- data: no data has been delivered for this task yet; say so when asked for figures.")
    return "<work_task>\nYou are working for this work task. Its charter:\n" + "\n".join(lines) + "\n</work_task>"
