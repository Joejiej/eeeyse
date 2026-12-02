"""通用模块定义：架构师由任务说明书生成，校验器检查结构与语义（《工作任务自动构建-设计》§3.4）。

两类模板：ranked（有数值指标的对象，按指标与增长排行）、stream（按时间到达的条目）。
"""
from __future__ import annotations

import json
import re
import sqlite3

from eeeyse.core import db
from eeeyse.core.outputs import wire_schema
from eeeyse.features.autopilot import schemas
from eeeyse.data.sources.items import by_id, current  # noqa: F401 —— 模块定义的读取在数据层
from eeeyse.llm import runner
from eeeyse.llm import call

KINDS = ["ranked", "stream"]
FIELD_TYPES = ["string", "text", "int", "float", "url", "datetime", "string[]"]
CARD_FIELDS = ["tagline", "what", "highlights", "why_matters", "audience", "caution"]
FREQS = ["daily", "weekdays", "weekly"]
DEFAULT_CHECKS = {"min_items": 5, "max_drop_pct": 60}
NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
CAT_ID = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_ATTEMPTS = 3
MAX_REQUIRED = 5
DERIVED = re.compile(r"(^|_)(category|categories|growth|delta|change|trend|relevance|score_by_eeeyse)(_|$)")

_S = {"type": "string"}
SCHEMA = wire_schema(schemas.ModuleSpec)          # 也用于 validate() 的结构校验


class ModuleError(ValueError):
    pass


def validate(spec: dict) -> list[str]:
    """语义校验（结构由 SCHEMA 校验）。返回错误列表，空表示有效。"""
    errs = runner.validate(spec, SCHEMA)
    if errs:
        return errs
    fields = {}
    for f in spec["fields"]:
        if not NAME.match(f["name"]):
            errs.append(f"字段名 {f['name']!r} 不合法：只能用小写字母、数字、下划线，字母开头，最长 32")
        if f["name"] in fields:
            errs.append(f"字段名 {f['name']} 重复")
        fields[f["name"]] = f
    e = spec["entity"]
    for role in ("key", "title", "url"):
        if e[role] not in fields:
            errs.append(f"entity.{role} = {e[role]!r} 不在 fields 里")
    if e["url"] in fields and fields[e["url"]]["type"] != "url":
        errs.append(f"entity.url 对应的字段 {e['url']} 类型应为 url")
    for role in ("key", "title"):
        if e[role] in fields and not fields[e[role]]["required"]:
            errs.append(f"entity.{role} 对应的字段 {e[role]} 必须是必填")
    if e["summary"] and e["summary"] not in fields:
        errs.append(f"entity.summary = {e['summary']!r} 不在 fields 里（没有就留空字符串）")
    if spec["kind"] == "stream" and not e["time"]:
        errs.append("信息流型（stream）必须指定 entity.time")
    if e["time"]:
        if e["time"] not in fields:
            errs.append(f"entity.time = {e['time']!r} 不在 fields 里")
        elif fields[e["time"]]["type"] != "datetime":
            errs.append(f"entity.time 对应的字段 {e['time']} 类型应为 datetime")
    names = set()
    for m in spec["metrics"]:
        if m["name"] not in fields:
            errs.append(f"指标 {m['name']} 不在 fields 里")
        elif fields[m["name"]]["type"] not in ("int", "float"):
            errs.append(f"指标 {m['name']} 的字段类型应为 int 或 float")
        if m["name"] in names:
            errs.append(f"指标 {m['name']} 重复")
        names.add(m["name"])
    if spec["kind"] == "ranked" and not spec["metrics"]:
        errs.append("排行型（ranked）至少要有 1 个指标")
    req = [f["name"] for f in spec["fields"] if f["required"]]
    if len(req) > MAX_REQUIRED:
        errs.append(f"必填字段 {len(req)} 个，最多 {MAX_REQUIRED} 个（缺任何一个必填字段整批都会被拒收）：{'、'.join(req)}")
    for f in spec["fields"]:
        if DERIVED.search(f["name"]):
            errs.append(f"字段 {f['name']} 看起来是 eeeyse 自己推导的内容（分类、增长、相关性由分析 / 计算得出），不要让交付方提供")
    cats = [c["id"] for c in spec["categories"]]
    if len(set(cats)) != len(cats):
        errs.append("分类 id 重复")
    for c in cats:
        if not CAT_ID.match(c):
            errs.append(f"分类 id {c!r} 不合法：小写字母开头，只含小写字母、数字、下划线")
    att = [a["name"] for a in spec["attachments"]]
    if len(set(att)) != len(att):
        errs.append("附件名重复")
    for a in spec["attachments"]:
        if not NAME.match(a["name"]):
            errs.append(f"附件名 {a['name']!r} 不合法")
        if a["name"] in fields:
            errs.append(f"附件名 {a['name']} 与字段重名")
        if not 1 <= a["max_kb"] <= 50:
            errs.append(f"附件 {a['name']} 的 max_kb 应在 1–50 之间")
    ck = spec["checks"]
    if ck["min_items"] < 1:
        errs.append("checks.min_items 至少为 1")
    if not 1 <= ck["max_drop_pct"] <= 100:
        errs.append("checks.max_drop_pct 应在 1–100 之间")
    if not HHMM.match(spec["cadence"]["at"]):
        errs.append("cadence.at 应为 HH:MM")
    if len(set(spec["cards"]["fields"])) != len(spec["cards"]["fields"]):
        errs.append("cards.fields 重复")
    return errs


SYSTEM = """<module_design_task>
Design the information module for this work task from its charter (in <work_task> and <charter>). The module definition tells the data acquisition side exactly what to deliver and tells the team how to analyse and present it. Output JSON only.
</module_design_task>

<choosing_the_template>
- kind "ranked": the tracked objects carry numbers that change over time (stars, downloads, prices, citations, scores). Daily output ranks them by the primary metric and its growth. Needs at least one metric.
- kind "stream": the tracked objects arrive over time and are read as items (papers, releases, articles, filings, policies). Daily output is the new items, grouped by category and ordered by relevance. entity.time is required.
Pick the one that fits the charter's main entity. If the charter tracks several entities, design the module around the most important one and mention the others in rationale.
</choosing_the_template>

<fields>
- fields: 4–12 raw facts the acquisition side can realistically deliver for this entity. Field names in lower_snake_case English; desc in Chinese.
- required: at most 5 fields — the key, title and url fields, the primary metric (ranked) or the time field (stream), and at most one more. Everything else optional: a batch is rejected whenever any required field is missing, so over-requiring blocks the whole task.
- Never ask the acquisition side for what eeeyse derives itself: categories (the Analyst assigns them), growth or change over time (computed from consecutive batches), relevance, and summaries, capabilities or judgments written from the material (the Editor writes them from attachments). Ask for the raw facts and long texts instead.
- entity: key = a stable unique identifier field (e.g. url, doi, id); title, url = fields for display (url must have type url); summary = a short text field or ""; time = the publish/update datetime field (required for stream).
- metrics: numeric fields only (int/float), first = primary metric. Empty for stream unless the items naturally carry numbers.
- categories: 2–6 categories that split the charter's scope in a way useful to the user; id in lower_snake_case, label and desc in Chinese.
- attachments: long texts the Editor needs to write cards (abstract, body, README, release notes), 0–3, max_kb 4–20 each.
- checks: min_items = the smallest batch that still makes a useful daily page; max_drop_pct = how far a batch may shrink versus the previous one before it is suspicious (typically 50–70).
- cards: which card fields the Editor writes, from: tagline, what, highlights, why_matters, audience, caution.
- cadence: freq daily / weekdays / weekly matching the charter's report cadence; at = local HH:MM when data should be ready.
- rationale: 2–4 sentences in Chinese explaining the template choice and the key trade-offs.
</fields>

<boundaries>
Describe what data is needed only. Do not describe where or how to collect it — collection belongs to the data acquisition side.
</boundaries>"""


def _charter_block(ch: dict) -> str:
    return "<charter>\n" + json.dumps({k: ch.get(k) for k in ("name", "summary", "goal", "scope_in", "scope_out", "entities",
                                                               "data_needs", "report", "success")}, ensure_ascii=False, indent=1) + "\n</charter>"


def draft(con: sqlite3.Connection, wid: str, *, run=None) -> dict:
    """调用架构师生成模块定义；语义校验不通过时带着错误重写，最多 MAX_ATTEMPTS 次。"""
    r = con.execute("SELECT charter FROM workspace WHERE id=?", (wid,)).fetchone()
    if r is None or not r["charter"]:
        raise ModuleError("任务还没有说明书")
    ch = json.loads(r["charter"])
    prompt = _charter_block(ch) + "\n\n<your_turn>\nDesign the module definition now.\n</your_turn>"
    errors: list[str] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        p = prompt if not errors else (prompt + "\n\n<validation_errors>\nYour previous definition was rejected:\n- "
                                       + "\n- ".join(errors[:10]) + "\nFix all of them.\n</validation_errors>")
        res = call.ask(con, "architect", p, output=schemas.ModuleSpec, system=SYSTEM, purpose="module_design", module=wid,
                       max_tokens=3000, timeout=240, run=run, error=ModuleError, fail="架构师没有给出有效的模块定义")
        errors = validate(res.data)
        if not errors:
            return save(con, wid, res.data, {"model": res.model, "attempts": attempt})
    raise ModuleError("模块定义连续 3 次没有通过校验：" + "；".join(errors[:5]))


def save(con: sqlite3.Connection, wid: str, spec: dict, meta: dict | None = None) -> dict:
    errs = validate(spec)
    if errs:
        raise ModuleError("模块定义无效：" + "；".join(errs[:5]))
    v = (con.execute("SELECT max(version) FROM module_def WHERE workspace_id=?", (wid,)).fetchone()[0] or 0) + 1
    mid = f"{wid}-m{v}"
    con.execute("UPDATE module_def SET status='retired' WHERE workspace_id=? AND status IN ('valid', 'active')", (wid,))
    con.execute("INSERT INTO module_def(id, workspace_id, version, kind, spec, status, created_at, meta) VALUES (?,?,?,?,?,?,?,?)",
                (mid, wid, v, spec["kind"], json.dumps(spec, ensure_ascii=False), "valid", db.now(),
                 json.dumps(meta or {}, ensure_ascii=False)))
    con.commit()
    db.event(con, "module.defined", wid, module=mid, template=spec["kind"])
    return current(con, wid)
