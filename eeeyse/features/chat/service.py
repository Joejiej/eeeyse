"""团队群聊：用户与各 Agent 在同一个对话里交流（规格 §5.8）。

- 用 `@角色` 指定谁回答（中文名或角色 id，一次最多 3 位）；不 @ 时由主管回答。
- Agent 的回答是「生成式 UI」：一组结构化组件（文字、项目卡片、表格、标签、要点、提示框、追问按钮），
  前端按类型渲染。组件在入库前做白名单清洗：未知类型丢弃、长度截断、链接只允许 http(s)。
- 回答带最近的聊天记录；主管、分析、编辑、专家还会带上当天榜单数据，卡片里的数字只能来自这些数据。
- 记录只存本机数据库，可一键清空。
"""
from __future__ import annotations

import json
import re
import sqlite3

from eeeyse.core import db, genui
from eeeyse.data.sources import items
from eeeyse.data.sources.github.context import _summaries, data_context  # noqa: F401
from eeeyse.llm import settings
from eeeyse.features import workspace
from eeeyse.features import hot
from eeeyse.features import rooms
from eeeyse.core.outputs import wire_schema
from eeeyse.features.chat import schemas
from eeeyse.llm import call

_S = {"type": "string"}
MAX_MENTIONS = 2
HISTORY_N = 12
DEFAULT_ROLE = "concierge"
DATA_ROLES = {"concierge", "analyst", "editor", "expert"}
# 群聊里只有主管和领域专家面对用户；数据管理、分析、编辑、审校、运维、架构师在幕后工作，
# 成果以速读卡、审校标记、构建进度等形式出现，不作为群聊成员（模型配置与用量仍在「设置」「系统」里）。
VISIBLE = ("concierge", "expert")
CHAT_ROLES = [r for r in settings.ROLES if r[0] in VISIBLE]
ROLE_NAME = {r[0]: r[1] for r in settings.ROLES if r[0] != "embedding"}     # 含幕后角色：历史消息仍按原名显示
ALIASES = {"专家": "expert", "domain expert": "expert", "domain_expert": "expert", "expert": "expert",
           "concierge": "concierge"}
MENTION_HINT = "To @-mention a teammate, use their Chinese name exactly: " + " ".join("@" + r[1] for r in CHAT_ROLES) + "."


class ChatError(ValueError):
    pass


def _name_map() -> dict[str, str]:
    m = {rid: rid for rid in VISIBLE} | {name: rid for rid, name in ROLE_NAME.items() if rid in VISIBLE} | ALIASES
    return dict(sorted(m.items(), key=lambda kv: -len(kv[0])))      # 长名优先：「领域专家」先于「专家」


def parse_mentions(text: str) -> tuple[list[str], list[str]]:
    """返回 (按出现顺序去重后的角色 id，最多 3 个；被截掉的角色 id)。不认识的 @ 忽略。"""
    names = _name_map()
    found: list[str] = []
    for m in re.finditer(r"[@＠]", text):
        rest = text[m.end():]
        for name, rid in names.items():
            if rest[:len(name)].lower() == name.lower():
                if rid not in found:
                    found.append(rid)
                break
    return found[:MAX_MENTIONS], found[MAX_MENTIONS:]


# ---------------------------------------------------------------- 存储

MAIN = "github-ai"


def _ws_check(con: sqlite3.Connection, wid: str) -> None:
    if not workspace.exists(con, wid):
        raise ChatError(f"没有工作任务 {wid}")


def thread_id(con: sqlite3.Connection, wid: str = MAIN) -> int:
    """每个工作任务一个团队群聊。"""
    r = con.execute("SELECT id FROM chat_thread WHERE workspace_id=? ORDER BY id LIMIT 1", (wid,)).fetchone()
    if r:
        return r["id"]
    _ws_check(con, wid)
    cur = con.execute("INSERT INTO chat_thread(title, created_at, workspace_id) VALUES ('团队群聊', ?, ?)", (db.now(), wid))
    con.commit()
    return cur.lastrowid


def _row(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "at": r["at"], "sender": r["sender"], "name": "你" if r["sender"] == "user" else
            ROLE_NAME.get(r["sender"], r["sender"]), "text": r["text"],
            "blocks": json.loads(r["blocks"]) if r["blocks"] else [],
            "mentions": json.loads(r["mentions"]) if r["mentions"] else [],
            "meta": json.loads(r["meta"]) if r["meta"] else {}}


def _insert(con, tid: int, sender: str, text: str, blocks=None, mentions=None, meta=None) -> dict:
    cur = con.execute("INSERT INTO chat_message(thread_id, at, sender, text, blocks, mentions, meta) VALUES (?,?,?,?,?,?,?)",
                      (tid, db.now(), sender, text,
                       json.dumps(blocks, ensure_ascii=False) if blocks else None,
                       json.dumps(mentions, ensure_ascii=False) if mentions else None,
                       json.dumps(meta, ensure_ascii=False) if meta else None))
    con.commit()
    return _row(con.execute("SELECT * FROM chat_message WHERE id=?", (cur.lastrowid,)).fetchone())


def messages(con: sqlite3.Connection, wid: str = MAIN, limit: int = 60) -> list[dict]:
    tid = thread_id(con, wid)
    rows = con.execute("SELECT * FROM chat_message WHERE thread_id=? ORDER BY id DESC LIMIT ?",
                       (tid, max(1, min(limit, 200)))).fetchall()
    return [_row(r) for r in reversed(rows)]


def clear(con: sqlite3.Connection, wid: str = MAIN) -> int:
    """只清空这个任务的群聊。"""
    n = con.execute("DELETE FROM chat_message WHERE thread_id=?", (thread_id(con, wid),)).rowcount
    con.commit()
    db.event(con, "chat_cleared", wid, messages=n)
    return n


ROOM_HINT = """
<research_room>
You can propose a research room (研讨室): an isolated space where you and the user study one question in depth, with pinned items, approved experiments on the data snapshot, and a reviewed report. Propose one by adding "room": {"title", "question", "pins"?: [item names from <data_context>, at most 5]} only when the user asks for one, or when the question clearly needs deep work (choosing between options, verifying a claim with data, a write-up) that a chat reply cannot settle. Nothing is created until the user clicks to open it; say so briefly in your text. At most one proposal per reply.
</research_room>"""
ROOM_FIELD = wire_schema(schemas.RoomProposal)
EXPERT_SCHEMA = wire_schema(schemas.ExpertReply)


def _room_proposal(v) -> dict | None:
    if not isinstance(v, dict):
        return None
    title, question = genui.clip(v.get("title"), 60), genui.clip(v.get("question"), 600)
    if not title:
        return None
    pins = list(dict.fromkeys(genui.clip(p, 200) for p in (v.get("pins") or [])[:5] if isinstance(p, str) and p.strip()))
    return {"title": title, "question": question, "pins": pins}


def roles() -> list[dict]:
    return [{"id": rid, "name": name, "desc": desc} for rid, name, _rt, desc in CHAT_ROLES]


def post_user(con: sqlite3.Connection, text: str, wid: str = MAIN) -> dict:
    text = text.strip()
    if not text:
        raise ChatError("消息不能为空")
    if len(text) > 4000:
        raise ChatError("消息太长（最多 4000 字）")
    mentions, dropped = parse_mentions(text)
    responders = mentions or [DEFAULT_ROLE]
    msg = _insert(con, thread_id(con, wid), "user", text, mentions=mentions or None)
    return {"message": msg, "responders": responders, "dropped": dropped}


# ---------------------------------------------------------------- 回答

CHAT_SYSTEM = """<group_chat>
You are replying in the group chat of this work task (see <work_task>). The user talks with two people here: the Concierge (主管), who leads the team and answers by default, and the Domain Expert (领域专家). The rest of the team (data steward, analyst, editor, reviewer, operator, architect) works behind the scenes; their output reaches you as data, cards and reviews. Speak for the team's work yourself — never ask the user to @-mention a behind-the-scenes role. If the other chat member replied to the same message just before you, their reply is at the end of <chat_history>; build on it instead of repeating it. If the Domain Expert is clearly better placed, say so in one line.
</group_chat>

<generative_ui>
Your reply is rendered as interface components, not as plain text. Return {"blocks": [...]}, at most 6 blocks, chosen to fit the content:
- text {"type":"text","text":...} — prose. Start with a short text block that answers directly. Plain text only, no Markdown.
- cards {"type":"cards","title"?,"items":[{"title","subtitle"?,"url"?,"tags"?:[...],"metrics"?:[{"label","value"}],"note"?}]} — one card per repository or item. For a repository use title = "owner/name", url = its GitHub URL, subtitle = what it is in one line, metrics such as 今日增长 / 总星数.
- table {"type":"table","title"?,"columns":[...],"rows":[[...]]} — when comparing 3 or more items on the same attributes. Cells are short strings.
- stats {"type":"stats","items":[{"label","value","delta"?,"hint"?,"tone"?:"up"|"down"|"flat"}]} — 2 to 4 headline numbers shown as big figures.
- tags {"type":"tags","items":[...]} — short keywords.
- kv {"type":"kv","items":[{"label","value"}]} — a few facts about one thing.
- list {"type":"list","ordered"?:bool,"items":[...]} — steps or key points.
- callout {"type":"callout","tone":"info"|"warn"|"success","title"?,"text"} — a caveat, risk, missing data, or a confirmation.
- actions {"type":"actions","items":[{"label","prompt"}]} — 1 to 3 follow-ups the user is likely to want next. label is a short button text; prompt is the full message sent when clicked, written as the user, and may @-mention a teammate (e.g. "@领域专家 …").
""" + MENTION_HINT + """
Prefer the simplest set of components that answers well; a short answer can be a single text block. When you would otherwise end by offering options in prose ("which one would you like…"), end with an actions block instead.
</generative_ui>

<grounding>
Every number, star count, growth figure, ranking or date you show must come from <data_context>, <hot_topics> or the chat history. When you mention a hot topic, keep its verification status (e.g. 仅有转述 means no primary source yet). Never estimate or invent figures. If the data needed is missing, say so in a warn callout and suggest how to get it. Do not claim to have run tasks, changed settings or contacted teammates — in this chat you can only answer.
</grounding>

<language>
Reply in the user's language (Chinese unless the user writes otherwise). Keep project names, code and URLs as they are.
</language>"""


def history_text(msgs: list[dict]) -> str:
    lines = []
    for m in msgs[-HISTORY_N:]:
        who = "User" if m["sender"] == "user" else f"{m['name']} ({m['sender']})"
        lines.append(f"{who}: {genui.clip(m['text'], 700)}")
    return "<chat_history>\n" + "\n".join(lines) + "\n</chat_history>"


def build_prompt(con: sqlite3.Connection, role: str, upto_id: int | None = None, wid: str = MAIN) -> str:
    msgs = messages(con, wid, 200)
    if upto_id is not None:
        # 截止到这条用户消息，加上同一轮里其他角色已经给出的回答（后发言的角色能看到前面的人说了什么）
        msgs = [m for m in msgs if m["id"] <= upto_id or m["meta"].get("reply_to") == upto_id]
    msgs = msgs[-HISTORY_N:]
    parts = []
    mod = workspace.data_module(con, wid)
    if role in DATA_ROLES and mod:                 # 没有数据的任务不带榜单（<work_task> 里已说明尚无数据）
        parts.append(data_context(con, mod))
    elif role in DATA_ROLES and workspace.has_data(con, wid):
        parts.append(items.data_context(con, wid))
    if role in VISIBLE:                            # 当天热点：主管和领域专家都知道今天领域里在发生什么
        ht = hot.context_text(con, wid)
        if ht:
            parts.append(ht)
    parts.append(history_text(msgs))
    last_user = next((m for m in reversed(msgs) if m["sender"] == "user"), None)
    parts.append("<your_turn>\nYou are " + ROLE_NAME.get(role, role) + f" ({role}). Reply to the user's latest message"
                 + (f": \"{genui.clip(last_user['text'], 600)}\"" if last_user else "") + "\n</your_turn>")
    return "\n\n".join(parts)


def reply(con: sqlite3.Connection, role: str, message_id: int, *, run=None) -> dict:
    """让某个角色回答指定的用户消息。成功时入库并返回消息；失败返回 ok=False（不入库，前端可重试）。"""
    if role not in ROLE_NAME:
        raise ChatError(f"没有角色 {role}")
    if role not in VISIBLE:
        raise ChatError(f"{ROLE_NAME[role]}在幕后工作，群聊里只有主管和领域专家回答")
    um = con.execute("SELECT m.*, t.workspace_id AS wid FROM chat_message m JOIN chat_thread t ON t.id = m.thread_id "
                     "WHERE m.id=? AND m.sender='user'", (message_id,)).fetchone()
    if um is None:
        raise ChatError("找不到这条消息（可能已被清空）")
    wid = um["wid"] or MAIN
    allowed = json.loads(um["mentions"]) if um["mentions"] else [DEFAULT_ROLE]
    if role not in allowed:
        raise ChatError(f"这条消息没有 @{ROLE_NAME[role]}")
    prompt = build_prompt(con, role, message_id, wid)
    try:
        r = call.ask(con, role, prompt, output=schemas.ExpertReply if role == "expert" else genui.Blocks,
                     system=CHAT_SYSTEM + (ROOM_HINT if role == "expert" else ""), purpose="chat", module=wid,
                     max_tokens=1800, timeout=180, run=run, fail="")
    except call.LLMError as e:
        return {"ok": False, "role": role, "name": ROLE_NAME[role], "error": str(e), "need_settings": e.need_settings}
    blocks = genui.sanitize((r.data or {}).get("blocks"))
    if not blocks:
        return {"ok": False, "role": role, "name": ROLE_NAME[role], "error": "模型返回的组件全部无效", "need_settings": False}
    meta = {"model": r.model, "provider_id": r.provider_id, "fallback": r.used_fallback, "latency_ms": r.latency_ms,
            "tokens_in": r.tokens_in, "tokens_out": r.tokens_out, "reply_to": message_id}
    room = _room_proposal((r.data or {}).get("room")) if role == "expert" else None
    if room:
        meta["room"] = room
    return {"ok": True, "message": _insert(con, um["thread_id"], role, genui.blocks_text(blocks), blocks=blocks, meta=meta)}


# ---------------------------------------------------------------- 从群聊开研讨室（专家提议，用户点击后才创建）

def open_room(con: sqlite3.Connection, message_id: int) -> dict:
    """按专家在群聊里的提议新开研讨室：带上议题、钉入提议的条目、附一份群聊摘录作为笔记。同一提议只开一次。"""
    r = con.execute("SELECT m.*, t.workspace_id AS wid FROM chat_message m JOIN chat_thread t ON t.id = m.thread_id WHERE m.id=?",
                    (message_id,)).fetchone()
    if r is None or r["sender"] != "expert":
        raise ChatError("找不到这条专家消息")
    meta = json.loads(r["meta"]) if r["meta"] else {}
    p = meta.get("room")
    if not p:
        raise ChatError("这条消息没有提议研讨室")
    wid = r["wid"] or MAIN
    if meta.get("room_id"):
        try:
            return {"room": rooms.get(con, meta["room_id"]), "existing": True}
        except rooms.RoomError:
            pass
    try:
        room = rooms.create(con, wid, p["title"], p.get("question") or "")
    except rooms.RoomError as e:
        raise ChatError(str(e)) from None
    missed = []
    for ref in p.get("pins") or []:
        try:
            rooms.pin_item(con, room["id"], ref)
        except rooms.RoomError:
            missed.append(ref)
    hist = [m for m in messages(con, wid, 200) if m["id"] <= message_id][-6:]
    excerpt = "\n\n".join(f"{m['name']}（{m['at'][5:16].replace('T', ' ')}）：{genui.clip(m['text'], 1500)}" for m in hist)
    rooms.add_text(con, room["id"], "note", "群聊摘录：研讨室由这段讨论发起", excerpt)
    meta["room_id"] = room["id"]
    con.execute("UPDATE chat_message SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), message_id))
    con.commit()
    db.event(con, "room.from_chat", wid, room=room["id"], message=message_id)
    return {"room": rooms.get(con, room["id"]), "existing": False, "missed_pins": missed}
