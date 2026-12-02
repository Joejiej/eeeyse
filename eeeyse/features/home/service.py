"""生成式首页：由主管按当天数据与用户画像编排概览页。

- 页面结构：{headline, lead, sections:[{title, size: wide|half|third, blocks:[生成式 UI 组件]}]}，组件与群聊共用
  （见 genui.BLOCK_TYPES），入库前同样做白名单清洗。
- 每个快照日生成一次（打开概览页时若已过期则自动生成），可手动重新生成；同一时间只允许一个生成任务。
- 没有模型或生成失败时，用数据直接拼出一版「数据版」概览，页面不会空白。
"""
from __future__ import annotations

import json
import sqlite3

from eeeyse.core import genui, jobs
from eeeyse.data.sources import items
from eeeyse.data.sources.github import boards
from eeeyse.data.sources.items import feed
from eeeyse.data.sources.github import cards
from eeeyse.data.sources.github import context as gh_context
from eeeyse.features import chat
from eeeyse.core import config
from eeeyse.core import db
from eeeyse.features import workspace
from eeeyse.llm import settings
from eeeyse.llm import call
from eeeyse.core.outputs import wire_schema
from eeeyse.features.home import schemas

MODULE = "github-ai"          # 1 号工作任务（默认）
ROLE = "concierge"
SIZES = ["wide", "half", "third"]
CAT = {"model": "模型", "agent": "Agent/工具", "semi": "AI 相关"}
_lock = jobs.lock("home")            # 同一时间只编排一份概览


class HomeError(RuntimeError):
    pass


HOME_SCHEMA = wire_schema(schemas.HomePage)

HOME_SYSTEM = """<home_page_task>
You are designing today's home page of eeeyse for the user — the first screen they see. Compose it from today's data in <data_context> and the user's profile, so that in under a minute the user knows what matters today and why it matters to them.
</home_page_task>

<page_structure>
Return {"headline", "lead", "sections"}:
- headline: one sentence (at most 30 Chinese characters) naming today's single most important takeaway — specific, not generic ("编码 Agent 编排工具今天领涨", not "今日 AI 项目动态").
- lead: 2–3 sentences expanding the headline: what moved, why it matters to this user.
- sections: 3 to 6 sections laid out on a bento grid. size "wide" spans the full row, "half" half, "third" a third; arrange sizes so rows fill (e.g. wide; half+half; third+third+third).
Recommended order, adapt to the day:
1. wide — today's key numbers as a stats block (snapshot date, the top growth figure, candidate count, a category signal).
2. wide or half — the projects that matter most today as cards (3–6), each with a one-line subtitle, metrics and a note on why it is worth the user's time.
3. half — "按你的画像推荐": 1–3 projects matched to the user's goals and focus areas, saying which profile field they match. If there is no profile, say so in a callout and recommend for a technically strong generalist.
4. half or third — category breakdown (table or stats) or a trend observation.
5. third — risks, caveats or data limits as a callout.
6. a section ending with an actions block: 2–3 follow-ups the user can click to continue in the team group chat (prompts may @-mention a teammate; use the Chinese names listed in <generative_ui>).
Each section holds at most 4 blocks. Do not repeat the same project in several sections unless the angle is clearly different.
</page_structure>

<generative_ui>
Blocks are the same components as in group chat:
text {"type":"text","text"} · stats {"type":"stats","items":[{"label","value","delta"?,"hint"?,"tone"?:"up"|"down"|"flat"}]} · cards {"type":"cards","items":[{"title","subtitle"?,"url"?,"tags"?,"metrics"?:[{"label","value"}],"note"?}]} · table {"type":"table","columns","rows"} · tags {"type":"tags","items"} · kv {"type":"kv","items":[{"label","value"}]} · list {"type":"list","ordered"?,"items"} · callout {"type":"callout","tone":"info"|"warn"|"success","title"?,"text"} · actions {"type":"actions","items":[{"label","prompt"}]}.
For a repository card: title = "owner/name", url = its GitHub URL. Plain text only, no Markdown.
""" + chat.MENTION_HINT + """
</generative_ui>

<grounding>
Every number, star count, growth figure, rank and date must come from <data_context>. Never estimate or invent figures. Summaries of what a project does must come from the one-line summaries provided; if you go beyond them, label it as your judgment.
</grounding>

<language>
Write in Chinese. Keep project names, code and URLs as they are.
</language>"""


def _module(con: sqlite3.Connection, wid: str) -> str | None:
    return workspace.data_module(con, wid)


def _daily(con: sqlite3.Connection, wid: str = MODULE) -> dict | None:
    mod = _module(con, wid)
    if not mod:
        return None
    try:
        return boards.daily(con, config.load(), module=mod)
    except LookupError:
        return None


def _category_context(d: dict) -> str:
    lines = []
    for key, c in d["categories"].items():
        g = "、".join(f"{r['full_name']} +{r['delta']}" for r in c["growth"][:3] if r.get("delta") is not None)
        lines.append(f"- {CAT.get(key, key)}: {c['count']} repositories" + (f"; fastest: {g}" if g else ""))
    return "Categories:\n" + "\n".join(lines)


def build_prompt(con: sqlite3.Connection, wid: str = MODULE) -> str:
    d = _daily(con, wid)
    ctx = gh_context.data_context(con, _module(con, wid) or wid, n=12)
    if d:
        ctx = ctx.replace("\n</data_context>", "\n\n" + _category_context(d) + "\n</data_context>")
    return ctx + "\n\n<your_turn>\nDesign today's home page now.\n</your_turn>"


def sanitize(data) -> dict | None:
    if not isinstance(data, dict):
        return None
    secs = []
    for sec in (data.get("sections") if isinstance(data.get("sections"), list) else [])[:7]:
        if not isinstance(sec, dict):
            continue
        blocks = genui.sanitize((sec.get("blocks") or [])[:4] if isinstance(sec.get("blocks"), list) else [])
        if blocks:
            secs.append({"title": genui.clip(sec.get("title"), 40), "size": sec.get("size") if sec.get("size") in SIZES
                         else "half", "blocks": blocks})
    headline = genui.clip(data.get("headline"), 60)
    if not headline or len(secs) < 2:
        return None
    return {"headline": headline, "lead": genui.clip(data.get("lead"), 400), "sections": secs}


def fallback(con: sqlite3.Connection, wid: str = MODULE) -> dict:
    """不调用模型、直接由数据拼出的概览（没有模型或生成失败时使用）。"""
    d = _daily(con, wid)
    if d is None:
        return {"headline": "还没有导入数据", "lead": "导入第一份快照后，这里会显示今天的重点。", "sections": [
            {"title": "开始", "size": "wide", "blocks": [{"type": "callout", "tone": "info", "title": "等待数据",
                                                          "text": "运行导入后刷新本页。"}]},
            {"title": "问团队", "size": "wide", "blocks": [{"type": "actions", "items": [
                {"label": "eeeyse 能做什么？", "prompt": "eeeyse 能为我做什么？"}]}]}]}
    sums = cards.summaries(config.load())
    g = d["growth"]
    top = g[0] if g else None
    delta_label = "今日增长" if d["growth_mode"] == "snapshot_delta" else "日均星数"

    def card(r: dict) -> dict:
        return {"title": r["full_name"], "url": r["url"],
                "subtitle": (sums.get(r["full_name"]) or {}).get("tagline") or (r.get("description") or "")[:80],
                "metrics": [{"label": delta_label, "value": f"+{r['delta']}"}, {"label": "总星数", "value": f"{r['stars']:,}"}],
                "tags": [CAT.get(r["category"], r["category"] or "")]}

    stats = [{"label": "快照日期", "value": d["date"][5:], "hint": d["captured_at"][11:16] + " 采集"},
             {"label": "候选仓库", "value": str(d["universe_size"])}]
    if top:
        stats.append({"label": "最高" + delta_label, "value": f"+{top['delta']}", "hint": top["full_name"], "tone": "up"})
    rows = [[CAT.get(k, k), str(c["count"]), (c["growth"][0]["full_name"] if c["growth"] else "—")]
            for k, c in d["categories"].items()]
    page = {"headline": f"{top['full_name']} 今日领涨" if top else f"{d['date']} 概览",
            "lead": "这是直接由数据生成的概览。为角色配置模型后，主管会结合你的画像重新编排，并写出今天的重点。",
            "sections": [
                {"title": "今日数字", "size": "wide", "blocks": [genui.sanitize([{"type": "stats", "items": stats}])[0]]},
                {"title": "增长最快", "size": "wide", "blocks": genui.sanitize([{"type": "cards", "items": [card(r) for r in g[:6]]}])},
                {"title": "分类", "size": "half", "blocks": genui.sanitize([{"type": "table", "columns": ["分类", "仓库数", "增长最快"], "rows": rows}])},
                {"title": "继续了解", "size": "half", "blocks": genui.sanitize([{"type": "actions", "items": [
                    {"label": "今天最值得看的是哪个？", "prompt": "@领域专家 根据我的画像，今天最值得我花时间看的项目是哪个？"},
                    {"label": "增长背后的原因", "prompt": "今天增长最快的项目为什么在涨？"}]}])},
            ]}
    return page


# ---------------------------------------------------------------- 存储

def _row(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "at": r["at"], "snapshot_day": r["snapshot_day"], "role": r["role"],
            "role_name": chat.ROLE_NAME.get(r["role"], r["role"]), "page": json.loads(r["data"]),
            "meta": json.loads(r["meta"]) if r["meta"] else {}}


def latest(con: sqlite3.Connection, wid: str = MODULE) -> dict | None:
    r = con.execute("SELECT * FROM home_page WHERE module=? ORDER BY id DESC LIMIT 1", (wid,)).fetchone()
    return _row(r) if r else None


def has_model(con: sqlite3.Connection) -> bool:
    settings._ensure(con)
    r = con.execute("SELECT provider_id, model FROM role_model WHERE role=?", (ROLE,)).fetchone()
    return bool(r and r["provider_id"] and r["model"])


def _generic_period(con: sqlite3.Connection, wid: str) -> str | None:
    """通用模块（自动构建的任务）最新一期有数据的日期。"""
    return items.latest_period(con, wid)


def state(con: sqlite3.Connection, wid: str = MODULE) -> dict:
    """任务主页的生成式概览状态。任务还没有数据时 available = False。"""
    if not _module(con, wid):
        day = _generic_period(con, wid)
        if day:
            cur = latest(con, wid)
            fresh = bool(cur and cur["snapshot_day"] == day)
            return {"available": True, "current": cur, "fallback": None if fresh else fallback_page(con, wid),
                    "snapshot_day": day, "stale": not fresh, "generating": _lock.locked(), "has_model": has_model(con)}
        return {"available": False, "current": None, "fallback": None, "snapshot_day": None, "stale": False,
                "generating": False, "has_model": has_model(con)}
    d = _daily(con, wid)
    day = d["date"] if d else None
    cur = latest(con, wid)
    return {"available": True, "current": cur, "fallback": None if cur and cur["snapshot_day"] == day else fallback(con, wid),
            "snapshot_day": day, "stale": cur is None or cur["snapshot_day"] != day,
            "generating": _lock.locked(), "has_model": has_model(con)}


def generate(con: sqlite3.Connection, wid: str = MODULE, *, run=None) -> dict:
    """调用该任务的主管生成任务主页并入库；正在生成时抛 HomeError。"""
    generic = None if _module(con, wid) else _generic_period(con, wid)
    if not _module(con, wid) and not generic:
        raise HomeError("这个任务还没有数据，暂时不能生成概览")
    if not _lock.acquire(blocking=False):
        raise HomeError("首页正在生成，请稍候")
    try:
        if generic:
            d = {"date": generic}
            prompt = items.data_context(con, wid) + "\n\n<your_turn>\nDesign today's home page now.\n</your_turn>"
        else:
            d = _daily(con, wid)
            prompt = build_prompt(con, wid)
        r = call.ask(con, ROLE, prompt, output=schemas.HomePage, system=HOME_SYSTEM, purpose="home", module=wid,
                     max_tokens=3200, timeout=240, run=run, error=HomeError, fail="")
        page = sanitize(r.data)
        if page is None:
            raise HomeError("模型返回的页面结构无效")
        meta = {"model": r.model, "provider_id": r.provider_id, "fallback": r.used_fallback,
                "latency_ms": r.latency_ms, "tokens_in": r.tokens_in, "tokens_out": r.tokens_out}
        cur = con.execute("INSERT INTO home_page(at, module, snapshot_day, role, data, meta) VALUES (?,?,?,?,?,?)",
                          (db.now(), wid, d["date"] if d else None, ROLE, json.dumps(page, ensure_ascii=False),
                           json.dumps(meta, ensure_ascii=False)))
        con.execute("DELETE FROM home_page WHERE module=? AND id NOT IN "
                    "(SELECT id FROM home_page WHERE module=? ORDER BY id DESC LIMIT 30)", (wid, wid))
        con.commit()
        return _row(con.execute("SELECT * FROM home_page WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        _lock.release()


def fallback_page(con: sqlite3.Connection, wid: str) -> dict:
    """不调用模型、直接由数据拼出的今日概览。"""
    f = feed(con, wid)
    stats = [{"label": "本期", "value": f["period"][5:], "hint": "上期 " + f["prev"] if f["prev"] else "第一期"},
             {"label": f["entity"], "value": str(len(f["items"])), "hint": f"新增 {sum(1 for i in f['items'] if i['new'])}"},
             {"label": "速读卡", "value": str(f["cards"])}]
    cards = [{"title": i["title"][:80], "url": i["url"], "subtitle": (i["card"] or {}).get("tagline") or i["summary"][:80],
              "tags": [i["category_label"]]} for i in f["focus"][:6]]
    return {"headline": f"{f['name']} · {f['period']}", "lead": "这是直接由数据生成的概览；主管编排后会替换为今天的重点。",
            "sections": [{"title": "本期数字", "size": "wide", "blocks": genui.sanitize([{"type": "stats", "items": stats}])},
                         {"title": "重点条目", "size": "wide", "blocks": genui.sanitize([{"type": "cards", "items": cards}]) or
                          [{"type": "text", "text": "本期没有条目。"}]}]}
