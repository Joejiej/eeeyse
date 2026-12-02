"""用户画像：基础画像（每个用户一份，所有任务共用）+ 任务画像（每个模块一份）。

原则
- 只保存用户确认过的字段；不保存对话原文。
- Agent 只能提出修改提议（一次最多 3 个字段，附简短理由），用户确认后才生效。
- 提议频率：同一层（基础 / 某个任务）7 天内最多一次。
- 每次变更写入历史，可回滚；用户可随时清空。
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from eeeyse.core.db import event, now


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class Field:
    key: str
    label: str            # 中文名（界面）
    en: str               # 英文名（提示词）
    kind: str             # text / list / choice
    hint: str = ""
    choices: tuple = ()
    max_items: int = 8


BASE_FIELDS = [
    Field("role", "角色与职责", "Role and responsibilities", "text", "例如：独立开发者，负责一个 AI 应用的产品与开发"),
    Field("background", "行业与背景", "Industry and background", "text", "例如：互联网 / 金融 / 教育；做过哪些相关工作"),
    Field("skills", "熟悉的技术与技能", "Skills and familiar technologies", "list", "例如：Python、TypeScript、RAG、提示词工程"),
    Field("level", "AI 领域的知识水平", "AI knowledge level", "choice", "", ("入门", "中级", "资深")),
    Field("learning_goals", "长期学习目标", "Long-term learning goals", "list", "例如：系统掌握 Agent 工程化"),
    Field("reading_depth", "阅读深度", "Preferred depth", "choice", "", ("概览", "适中", "深入")),
    Field("reading_length", "阅读长度", "Preferred length", "choice", "", ("短", "中", "长")),
    Field("avoid", "不想看到的内容", "Content to avoid", "list", "例如：营销软文、纯融资新闻"),
]

TASK_FIELDS = [
    Field("goal", "这个任务要解决什么", "What this task should achieve", "text", "例如：跟进 AI Agent 生态，用于技术选型与写作选题"),
    Field("scenarios", "应用场景", "Usage scenarios", "list", "例如：技术选型、团队周会分享、公众号选题"),
    Field("depth", "这个任务需要的深度", "Depth needed for this task", "choice", "覆盖基础画像的「阅读深度」", ("概览", "适中", "深入")),
    Field("focus", "重点关注", "Focus areas", "list", "例如：Agent 框架、MCP、编码 Agent"),
    Field("exclude", "不关注", "Out of scope", "list", "例如：纯模型权重发布"),
    Field("watchlist", "关注列表（项目）", "Watchlist", "list", "例如：NousResearch/hermes-agent", max_items=30),
]

FIELDS = {"base": {f.key: f for f in BASE_FIELDS}, "task": {f.key: f for f in TASK_FIELDS}}
OVERRIDES = {"depth": "reading_depth"}            # 任务字段 → 被覆盖的基础字段
MAX_TEXT = 300
PROPOSAL_WINDOW_DAYS = 7
PROFILE_ROLES = {"concierge", "analyst", "editor", "expert", "architect"}


# ---------------------------------------------------------------- 校验与读写

def _clean(layer: str, key: str, value):
    f = FIELDS[layer].get(key)
    if f is None:
        raise ProfileError(f"{'基础' if layer == 'base' else '任务'}画像没有字段 {key}")
    if value is None or value == "" or value == []:
        return None
    if f.kind == "list":
        items = value if isinstance(value, list) else [x for x in str(value).replace("，", ",").split(",")]
        items = [str(x).strip()[:80] for x in items if str(x).strip()]
        out = list(dict.fromkeys(items))
        if len(out) > f.max_items:
            raise ProfileError(f"「{f.label}」最多 {f.max_items} 项")
        return out or None
    text = str(value).strip()
    if f.kind == "choice" and text not in f.choices:
        raise ProfileError(f"「{f.label}」只能是：{'、'.join(f.choices)}")
    if len(text) > MAX_TEXT:
        raise ProfileError(f"「{f.label}」最多 {MAX_TEXT} 字")
    return text or None


def _layer(layer: str, module: str | None) -> tuple[str, str]:
    if layer not in FIELDS:
        raise ProfileError("layer 只能是 base 或 task")
    mod = (module or "").strip() if layer == "task" else ""
    if layer == "task" and not mod:
        raise ProfileError("任务画像需要指定模块")
    return layer, mod


def get_layer(con: sqlite3.Connection, layer: str, module: str | None = None) -> dict:
    layer, mod = _layer(layer, module)
    return {r["field"]: json.loads(r["value"]) for r in
            con.execute("SELECT field, value FROM profile_field WHERE layer=? AND module=?", (layer, mod))}


def _set_field(con: sqlite3.Connection, layer: str, mod: str, key: str, value, source: str) -> bool:
    old = con.execute("SELECT value FROM profile_field WHERE layer=? AND module=? AND field=?", (layer, mod, key)).fetchone()
    new_json = None if value is None else json.dumps(value, ensure_ascii=False)
    if (old["value"] if old else None) == new_json:
        return False
    if value is None:
        con.execute("DELETE FROM profile_field WHERE layer=? AND module=? AND field=?", (layer, mod, key))
    else:
        con.execute("INSERT INTO profile_field VALUES (?,?,?,?,?,?) ON CONFLICT(layer, module, field) "
                    "DO UPDATE SET value=excluded.value, source=excluded.source, updated_at=excluded.updated_at",
                    (layer, mod, key, new_json, source, now()))
    con.execute("INSERT INTO profile_history(at, layer, module, field, old_value, new_value, source) VALUES (?,?,?,?,?,?,?)",
                (now(), layer, mod, key, old["value"] if old else None, new_json, source))
    return True


def save_layer(con: sqlite3.Connection, layer: str, module: str | None, values: dict, source: str = "user") -> int:
    """用户保存表单：提交的字段覆盖保存（空值 = 清除该字段）。返回变更字段数。"""
    layer, mod = _layer(layer, module)
    cleaned = {k: _clean(layer, k, v) for k, v in values.items()}
    with con:
        n = sum(_set_field(con, layer, mod, k, v, source) for k, v in cleaned.items())
        if n:
            event(con, "profile.save", f"{layer}:{mod}", fields=n)
    return n


def clear_all(con: sqlite3.Connection) -> None:
    with con:
        con.execute("DELETE FROM profile_field")
        con.execute("DELETE FROM profile_history")
        con.execute("DELETE FROM profile_proposal")
        event(con, "profile.clear", None)


# ---------------------------------------------------------------- 合并视图

def merged(con: sqlite3.Connection, module: str | None) -> list[dict]:
    """合并后的画像：任务画像覆盖基础画像的同名 / 对应字段；每项注明来自哪一层。"""
    base = get_layer(con, "base")
    task = get_layer(con, "task", module) if module else {}
    overridden = {OVERRIDES[k] for k in task if k in OVERRIDES}
    out = []
    for f in BASE_FIELDS:
        if f.key in base and f.key not in overridden:
            out.append({"key": f.key, "label": f.label, "en": f.en, "value": base[f.key], "layer": "base"})
    for f in TASK_FIELDS:
        if f.key in task:
            out.append({"key": f.key, "label": f.label, "en": f.en, "value": task[f.key], "layer": "task"})
    return out


def render(con: sqlite3.Connection, module: str | None) -> str:
    """给 Agent 的 <user_profile> 块；没有任何字段时返回空串。"""
    items = merged(con, module)
    if not items:
        return ""
    lines = []
    for it in items:
        v = "; ".join(it["value"]) if isinstance(it["value"], list) else it["value"]
        lines.append(f"- {it['en']} [{'base profile' if it['layer'] == 'base' else 'task profile: ' + module}]: {v}")
    return ("<user_profile>\nConfirmed by the user. Task-profile fields override the base profile.\n"
            + "\n".join(lines) + "\n</user_profile>")


# ---------------------------------------------------------------- 修改提议

def propose(con: sqlite3.Connection, layer: str, module: str | None, changes: list[dict], reason: str, proposed_by: str) -> int:
    layer, mod = _layer(layer, module)
    if not changes or len(changes) > 3:
        raise ProfileError("一次提议需包含 1–3 个字段")
    reason = (reason or "").strip()
    if not reason or len(reason) > 200:
        raise ProfileError("提议需附简短理由（200 字以内）")
    cleaned = [{"field": c["field"], "value": _clean(layer, c["field"], c.get("value"))} for c in changes]
    since = (datetime.now().astimezone() - timedelta(days=PROPOSAL_WINDOW_DAYS)).isoformat(timespec="seconds")
    recent = con.execute("SELECT at FROM profile_proposal WHERE layer=? AND module=? AND at >= ? ORDER BY at DESC LIMIT 1",
                         (layer, mod, since)).fetchone()
    if recent:
        raise ProfileError(f"{'基础' if layer == 'base' else '该任务的'}画像 {PROPOSAL_WINDOW_DAYS} 天内已有提议（{recent['at'][:10]}），请稍后再提")
    with con:
        pid = con.execute("INSERT INTO profile_proposal(at, layer, module, changes, reason, proposed_by) VALUES (?,?,?,?,?,?)",
                          (now(), layer, mod, json.dumps(cleaned, ensure_ascii=False), reason, proposed_by)).lastrowid
        event(con, "profile.propose", f"{layer}:{mod}", id=pid, by=proposed_by)
    return pid


def decide(con: sqlite3.Connection, pid: int, approve: bool) -> None:
    row = con.execute("SELECT * FROM profile_proposal WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise ProfileError("没有这条提议")
    if row["status"] != "pending":
        raise ProfileError("这条提议已处理过")
    with con:
        if approve:
            for c in json.loads(row["changes"]):
                _set_field(con, row["layer"], row["module"], c["field"], c["value"], f"proposal:{pid}")
        con.execute("UPDATE profile_proposal SET status=?, decided_at=? WHERE id=?",
                    ("approved" if approve else "rejected", now(), pid))
        event(con, "profile.decide", str(pid), approved=approve)


def rollback(con: sqlite3.Connection, history_id: int) -> None:
    """把某次变更的字段恢复到变更前的值。"""
    h = con.execute("SELECT * FROM profile_history WHERE id=?", (history_id,)).fetchone()
    if h is None:
        raise ProfileError("没有这条历史")
    value = json.loads(h["old_value"]) if h["old_value"] is not None else None
    with con:
        _set_field(con, h["layer"], h["module"], h["field"], value, f"rollback:{history_id}")
        event(con, "profile.rollback", str(history_id))


# ---------------------------------------------------------------- 画像标签（给页面展示）

TAG_GROUPS = [("identity", "身份"), ("skills", "技术"), ("goals", "想学"), ("prefs", "偏好"), ("avoid", "不看"),
              ("task", "本模块关注")]


def tags(con: sqlite3.Connection, module: str | None) -> dict:
    """把合并后的画像转成分组标签。每个标签：{text, title(完整内容), layer, field}。"""
    groups: dict[str, list] = {g: [] for g, _ in TAG_GROUPS}

    def add(group, text, title, it):
        text = str(text).strip()
        if text:
            groups[group].append({"text": text, "title": title, "layer": it["layer"], "field": it["key"]})

    for it in merged(con, module):
        k, v = it["key"], it["value"]
        items = v if isinstance(v, list) else [v]
        if k == "role":
            head, _, detail = str(v).partition("：")
            add("identity", head, str(v), it)
        elif k == "background":
            add("identity", str(v).partition("：")[0], str(v), it)
        elif k == "level":
            add("identity", f"AI {v}", f"AI 领域水平：{v}", it)
        elif k == "skills":
            for x in items:
                add("skills", x, f"熟悉：{x}", it)
        elif k == "learning_goals":
            for x in items:
                add("goals", x, f"想学：{x}", it)
        elif k in ("reading_depth", "depth"):
            add("prefs", f"深度 · {v}", f"内容深度：{v}" + ("（本模块）" if k == "depth" else ""), it)
        elif k == "reading_length":
            add("prefs", f"长度 · {v}", f"内容长度：{v}", it)
        elif k == "avoid":
            for x in items:
                add("avoid", x, f"不想看到：{x}", it)
        elif k == "goal":
            head, _, detail = str(v).partition("：")
            for x in [y for y in head.split("、") if y]:
                add("task", x, f"目标：{v}", it)
        elif k == "scenarios":
            for x in items:
                add("task", f"场景 · {x}", f"应用场景：{x}", it)
        elif k == "focus":
            for x in items:
                add("task", x, f"重点关注：{x}", it)
        elif k == "exclude":
            for x in items:
                add("task", f"不关注 · {x}", f"不关注：{x}", it)
        elif k == "watchlist":
            for x in items:
                add("task", f"★ {x}", f"关注项目：{x}", it)
    out = [{"group": g, "label": lbl, "tags": groups[g]} for g, lbl in TAG_GROUPS if groups[g]]
    return {"module": module, "groups": out, "count": sum(len(g["tags"]) for g in out),
            "base_ready": bool(get_layer(con, "base")), "task_ready": bool(get_layer(con, "task", module)) if module else False}


# ---------------------------------------------------------------- 给页面的整体快照

def _field_meta(f: Field) -> dict:
    return {"key": f.key, "label": f.label, "kind": f.kind, "hint": f.hint, "choices": list(f.choices), "max_items": f.max_items}


def snapshot(con: sqlite3.Connection, module: str) -> dict:
    def label(layer, key):
        f = FIELDS.get(layer, {}).get(key)
        return f.label if f else key
    proposals = []
    for r in con.execute("SELECT * FROM profile_proposal ORDER BY id DESC LIMIT 30"):
        proposals.append({"id": r["id"], "at": r["at"], "layer": r["layer"], "module": r["module"], "status": r["status"],
                          "reason": r["reason"], "proposed_by": r["proposed_by"], "decided_at": r["decided_at"],
                          "changes": [{**c, "label": label(r["layer"], c["field"])} for c in json.loads(r["changes"])]})
    history = []
    for r in con.execute("SELECT * FROM profile_history ORDER BY id DESC LIMIT 50"):
        history.append({"id": r["id"], "at": r["at"], "layer": r["layer"], "module": r["module"], "field": r["field"],
                        "label": label(r["layer"], r["field"]), "source": r["source"],
                        "old": json.loads(r["old_value"]) if r["old_value"] else None,
                        "new": json.loads(r["new_value"]) if r["new_value"] else None})
    return {
        "module": module,
        "fields": {"base": [_field_meta(f) for f in BASE_FIELDS], "task": [_field_meta(f) for f in TASK_FIELDS]},
        "base": get_layer(con, "base"), "task": get_layer(con, "task", module),
        "merged": merged(con, module), "rendered": render(con, module), "tags": tags(con, module),
        "proposals": proposals, "history": history,
    }


# ---------------------------------------------------------------- 画像初始化：固定问答模板

@dataclass(frozen=True)
class Question:
    id: str
    field: str
    title: str
    why: str                       # 为什么问（显示给用户）
    mode: str                      # single / multi / single_detail / multi_text / text_list
    options: tuple = ()
    allow_other: bool = True
    optional: bool = False
    detail_hint: str = ""


QUESTIONNAIRE = {
    "base": [
        Question("role", "role", "你目前的主要角色是？", "决定内容从哪个视角切入。", "single_detail",
                 ("工程师 / 开发者", "产品经理", "研究员 / 学生", "创业者 / 管理者", "设计 / 内容创作"),
                 detail_hint="具体负责什么？例如：负责公司内部客服 Agent 的后端（可选）"),
        Question("background", "background", "你所在的行业或领域？", "用来挑选和你行业相关的案例。", "single_detail",
                 ("互联网", "金融", "教育", "制造", "医疗健康", "政府 / 公共服务"),
                 optional=True, detail_hint="补充背景，例如：做过三年推荐系统（可选）"),
        Question("skills", "skills", "你比较熟悉哪些技术？", "避免解释你已经懂的东西。", "multi",
                 ("Python", "TypeScript / JavaScript", "Java", "Go", "Rust", "前端", "后端", "运维 / 云",
                  "数据分析", "机器学习", "LLM 应用开发", "RAG", "Agent 开发", "提示词工程")),
        Question("level", "level", "你在 AI 领域目前的水平？", "决定讲解的起点。", "single",
                 ("入门", "中级", "资深"), allow_other=False),
        Question("learning_goals", "learning_goals", "接下来最想学什么？", "「可以学什么」会优先围绕这些方向。", "multi",
                 ("Agent 工程化", "RAG / 检索", "模型微调", "推理与部署", "评估与可观测性", "多模态",
                  "AI 产品设计", "提示词工程")),
        Question("reading_depth", "reading_depth", "你更喜欢多深的内容？", "", "single",
                 ("概览", "适中", "深入"), allow_other=False),
        Question("reading_length", "reading_length", "每条内容希望多长？", "", "single",
                 ("短", "中", "长"), allow_other=False),
        Question("avoid", "avoid", "有哪些内容你不想看到？", "这些内容会被尽量过滤掉。", "multi",
                 ("营销软文", "融资新闻", "入门科普", "纯理论推导", "八卦 / 争议"), optional=True),
    ],
    "task": [
        Question("goal", "goal", "你希望这份日报主要帮你做什么？", "专家日评会围绕这个目标给建议。", "multi_text",
                 ("技术选型", "跟进行业动态", "找可借鉴的工程实践", "写作 / 分享选题", "学习新技术")),
        Question("scenarios", "scenarios", "会在哪些场景用到？", "「对你的工作」会举这些场景的例子。", "multi",
                 ("项目选型", "团队分享 / 周会", "写文章 / 公众号", "个人学习", "商业 / 投资判断"), optional=True),
        Question("depth", "depth", "这个模块需要多深？", "不选则沿用基础画像的阅读深度。", "single",
                 ("概览", "适中", "深入"), allow_other=False, optional=True),
        Question("focus", "focus", "重点关注哪些方向？", "这些方向的项目会被优先挑选和点评。", "multi",
                 ("Agent 框架", "MCP / 工具调用", "编码 Agent", "RAG / 检索", "推理与部署", "模型训练 / 微调",
                  "多模态", "评估与可观测性", "AI 应用 / 产品")),
        Question("exclude", "exclude", "不关注哪些方向？", "", "multi",
                 ("纯模型权重发布", "课程 / 清单类", "营销类项目", "游戏 / 娱乐"), optional=True),
        Question("watchlist", "watchlist", "有想长期关注的项目吗？", "这些项目有新动态时会优先出现在日评里。", "text_list",
                 optional=True, detail_hint="填 owner/repo，多个用逗号分隔，例如 NousResearch/hermes-agent"),
    ],
}


def questionnaire(con: sqlite3.Connection, layer: str, module: str | None) -> dict:
    """问答模板 + 根据已保存的画像预填的答案。"""
    layer, mod = _layer(layer, module)
    current = get_layer(con, layer, mod or None)
    qs = []
    for q in QUESTIONNAIRE[layer]:
        qs.append({"id": q.id, "field": q.field, "title": q.title, "why": q.why, "mode": q.mode,
                   "options": list(q.options), "allow_other": q.allow_other, "optional": q.optional,
                   "detail_hint": q.detail_hint, "max_items": FIELDS[layer][q.field].max_items,
                   "prefill": _prefill(q, current.get(q.field))})
    base_ready = bool(get_layer(con, "base")) if layer == "task" else True
    return {"layer": layer, "module": mod, "questions": qs, "base_ready": base_ready}


def _prefill(q: Question, v) -> dict:
    """把已保存的值还原成问答的预选状态。"""
    pre = {"choices": [], "other": "", "detail": ""}
    if v is None:
        return pre

    def pick(items):
        pre["choices"] = [x for x in items if x in q.options]
        pre["other"] = "，".join(x for x in items if x not in q.options)

    if q.mode == "single":
        pick([v])
    elif q.mode == "single_detail":
        head, _, detail = str(v).partition("：")
        pick([head])
        pre["detail"] = detail
    elif q.mode == "multi":
        pick(v)
    elif q.mode == "multi_text":
        head, _, detail = str(v).partition("：")
        pick([x for x in head.split("、") if x])
        pre["detail"] = detail
    else:                                            # text_list
        pre["detail"] = "，".join(v)
    return pre


def _split(text: str) -> list[str]:
    return [x.strip() for x in str(text or "").replace("，", ",").replace("、", ",").split(",") if x.strip()]


def answers_to_values(layer: str, answers: dict) -> dict:
    """把问答结果组装成画像字段值（并按模板校验）。answers: {question_id: {choices, other, detail}}"""
    out = {}
    for q in QUESTIONNAIRE[layer]:
        a = answers.get(q.id) or {}
        choices = [c for c in (a.get("choices") or []) if c in q.options]
        other = _split(a.get("other", "")) if q.allow_other else []
        detail = str(a.get("detail") or "").strip()
        if q.mode == "single":
            value = (choices[:1] or other[:1] or [None])[0]
        elif q.mode == "single_detail":
            head = (choices[:1] or ([a.get("other", "").strip()] if a.get("other", "").strip() else []) or [None])[0]
            value = (f"{head}：{detail}" if head and detail else head or (detail or None))
        elif q.mode == "multi":
            value = list(dict.fromkeys(choices + other)) or None
        elif q.mode == "multi_text":
            items = list(dict.fromkeys(choices + other))
            value = ("、".join(items) + (f"：{detail}" if detail else "")) if items else (detail or None)
        else:                                       # text_list
            value = _split(detail) or None
        out[q.field] = _clean(layer, q.field, value)
    return out


def missing_required(layer: str, values: dict) -> list[str]:
    return [q.title for q in QUESTIONNAIRE[layer] if not q.optional and not values.get(q.field)]


def interview(con: sqlite3.Connection, layer: str, module: str | None, answers: dict, dry_run: bool = False) -> dict:
    """问答完成：dry_run 时只返回汇总；否则保存（来源记为 interview）。"""
    layer, mod = _layer(layer, module)
    values = answers_to_values(layer, answers)
    summary = [{"field": q.field, "label": FIELDS[layer][q.field].label, "value": values.get(q.field)}
               for q in QUESTIONNAIRE[layer]]
    result = {"summary": summary, "missing": missing_required(layer, values), "changed": 0}
    if not dry_run:
        result["changed"] = save_layer(con, layer, mod or None, values, source="interview")
    return result
