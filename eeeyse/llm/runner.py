"""按角色运行一次模型调用：选模型（主 / 备用）→ 调用 → （可选）校验结构化输出并重试 → 记录用量。

v1 运行时为 direct：直接调用服务商接口。OpenCode / Hermes 适配器接入后，按角色配置的 runtime 分派。
"""
from __future__ import annotations

import json
import re
import sqlite3
import urllib.error
from dataclasses import dataclass, field

from eeeyse.llm import settings
from eeeyse.llm import client as llm
from eeeyse.llm import usage
from datetime import datetime

MAX_ATTEMPTS = 3          # 结构化输出：首次 + 最多 2 次带错误反馈的重试
# 上下文提供者：<work_task>、<expert_persona> 放在调用方 system 之前（"task"），<user_profile> 放在之后（"profile"）。
# 由组装层登记（工作任务、画像），模型层不依赖业务模块。
_providers: dict[str, list] = {"task": [], "profile": []}


def register_context(slot: str, fn) -> None:
    """fn(con, role, module) -> str；slot 为 "task" 或 "profile"。"""
    if fn not in _providers[slot]:
        _providers[slot].append(fn)


def _provide(slot: str, con, role: str, module: str | None) -> str:
    return "\n\n".join(x for x in (fn(con, role, module) for fn in _providers[slot]) if x)


PROMPTS = __import__("pathlib").Path(__file__).resolve().parent / "prompts"


def role_prompt(role: str) -> str:
    """角色的系统提示词 = 通用要求（_common.md）+ 角色职责（<role>.md）。没有文件则为空。"""
    parts = []
    for name in ("_common", role):
        f = PROMPTS / f"{name}.md"
        if f.exists():
            parts.append(f.read_text(encoding="utf-8").strip())
    return "\n\n".join(parts) if len(parts) == 2 else ""


class RunError(Exception):
    pass


@dataclass
class RunResult:
    ok: bool
    text: str = ""
    data: object = None
    provider_id: str | None = None
    model: str | None = None
    used_fallback: bool = False
    attempts: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    errors: list[str] = field(default_factory=list)
    status: str | None = None                    # 结构化任务：done / needs_input / blocked
    open_questions: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- 结构化输出校验（JSON Schema 的常用子集）

TYPES = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float), "boolean": bool}


def validate(value, schema: dict, path: str = "$") -> list[str]:
    errs: list[str] = []
    t = schema.get("type")
    if t:
        ok = isinstance(value, TYPES[t]) and not (t in ("integer", "number") and isinstance(value, bool))
        if not ok:
            return [f"{path} 应为 {t}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path} 取值应为 {schema['enum']} 之一")
    if t == "object":
        for k in schema.get("required", []):
            if k not in value:
                errs.append(f"{path}.{k} 缺失")
        for k, sub in (schema.get("properties") or {}).items():
            if k in value:
                errs += validate(value[k], sub, f"{path}.{k}")
    if t == "array":
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append(f"{path} 至少 {schema['minItems']} 项")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append(f"{path} 至多 {schema['maxItems']} 项")
        if "items" in schema:
            for i, v in enumerate(value):
                errs += validate(v, schema["items"], f"{path}[{i}]")
    if t == "string":
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append(f"{path} 太短")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errs.append(f"{path} 太长（>{schema['maxLength']}）")
    return errs


STATUSES = ["done", "needs_input", "blocked"]


def envelope(schema: dict) -> dict:
    """结构化任务的统一外层：status / result / open_questions / flags。result 只在 status=done 时按任务 schema 校验。"""
    return {"type": "object", "required": ["status", "result", "open_questions", "flags"],
            "properties": {"status": {"type": "string", "enum": STATUSES},
                           "result": schema,
                           "open_questions": {"type": "array", "items": {"type": "string"}},
                           "flags": {"type": "array", "items": {"type": "string"}}}}


def validate_envelope(value, schema: dict) -> list[str]:
    outer = {"type": "object", "required": ["status", "result", "open_questions", "flags"],
             "properties": {"status": {"type": "string", "enum": STATUSES},
                            "open_questions": {"type": "array", "items": {"type": "string"}},
                            "flags": {"type": "array", "items": {"type": "string"}}}}
    errs = validate(value, outer)
    if errs:
        return errs
    if value["status"] == "done":
        return validate(value["result"], schema, "$.result")
    if not value["open_questions"] and not value["flags"]:
        return ["status 不是 done 时，open_questions 或 flags 至少写一项说明原因"]
    return []


def runtime_context(role: str, purpose: str, module: str | None, task_id: str | None) -> str:
    now = datetime.now().astimezone()
    lines = [f"- current_time: {now.strftime('%Y-%m-%d %H:%M')} ({now.strftime('%A')}, UTC{now.strftime('%z')[:3]}:{now.strftime('%z')[3:]})",
             f"- your_role: {role}", f"- call_purpose: {purpose}"]
    if module:
        lines.append(f"- module: {module}")
    if task_id:
        lines.append(f"- task_id: {task_id}")
    return "<runtime_context>\n" + "\n".join(lines) + "\n</runtime_context>"


FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)


def parse_json(text: str):
    t = FENCE.sub("", (text or "").strip())
    try:
        return json.loads(t)
    except ValueError:
        a, b = t.find("{"), t.rfind("}")
        if a != -1 and b > a:
            return json.loads(t[a:b + 1])
        raise


# ---------------------------------------------------------------- 运行

def _target(con: sqlite3.Connection, pid: str | None, model: str | None):
    if not pid or not model:
        return None
    row = con.execute("SELECT * FROM provider WHERE id=?", (pid,)).fetchone()
    if row is None or not row["enabled"]:
        return None
    k = settings.CATALOG_BY_ID.get(pid)
    needs_key = k.needs_key if k else True
    key = settings.get_key(pid) if needs_key else None
    if needs_key and not key:
        return None
    return row, key, model


def _err(e: Exception, key: str | None) -> str:
    if isinstance(e, llm.LLMError) and e.http is not None:
        msg = settings._safe_msg(e.http, key) + (f" · {e.detail}" if e.detail else "")
    elif isinstance(e, urllib.error.HTTPError):
        detail = llm.http_detail(e)
        msg = settings._safe_msg(e, key) + (f" · {detail}" if detail else "")
    else:
        msg = settings._safe_msg(e, key)
    return msg.replace(key, "…")[:240] if key else msg[:240]


def run(con: sqlite3.Connection, role: str, prompt: str, *, system: str = "", schema: dict | None = None,
        max_tokens: int = 1024, purpose: str = "task", task_id: str | None = None, module: str | None = None,
        use_envelope: bool = True, timeout: float = llm.TIMEOUT) -> RunResult:
    settings._ensure(con)
    r = con.execute("SELECT * FROM role_model WHERE role=?", (role,)).fetchone()
    if r is None:
        raise RunError(f"没有角色 {role}")
    targets = [(t, False) for t in [_target(con, r["provider_id"], r["model"])] if t]
    if r["fallback_provider"]:
        targets += [(t, True) for t in [_target(con, r["fallback_provider"], r["fallback_model"])] if t]
    if not targets:
        raise RunError(f"角色「{role}」没有可用的模型：请在设置页为它选择服务商与模型，并确认服务商已启用、已设置 Key")

    base = role_prompt(role)
    ctx = runtime_context(role, purpose, module, task_id) if base else ""
    task = _provide("task", con, role, module) if base else ""
    prof = _provide("profile", con, role, module) if base else ""
    sys_msg = "\n\n".join(x for x in (base, task, system, prof, ctx) if x)
    wire_schema = envelope(schema) if (schema is not None and use_envelope) else schema
    if schema is not None:
        sys_msg = (sys_msg + "\n\n" if sys_msg else "") + (
            "<output_contract>\nOutput exactly one JSON value and nothing else — no explanation, no code fences. "
            "It must match this JSON Schema:\n" + json.dumps(wire_schema, ensure_ascii=False)
            + ("\nSet status to \"done\" with the full result when you can complete the task. If you cannot, set "
               "status to \"needs_input\" or \"blocked\", set result to null, and explain in open_questions or flags."
               if use_envelope else "") + "\n</output_contract>")
    res = RunResult(ok=False)
    for (row, key, model), is_fb in targets:
        messages = ([{"role": "system", "content": sys_msg}] if sys_msg else []) + [{"role": "user", "content": prompt}]
        for attempt in range(1, (MAX_ATTEMPTS if schema is not None else 1) + 1):
            res.attempts += 1
            try:
                out = llm.chat(row["kind"], row["base_url"], key, model, messages, max_tokens=max_tokens,
                               json_mode=schema is not None, timeout=timeout)
            except Exception as e:  # noqa: BLE001 —— 调用失败：记录后换备用模型
                msg = _err(e, key)
                res.errors.append(f"{model}: {msg}")
                usage.record(con, role=role, purpose=purpose, runtime="direct", provider_id=row["id"], model=model,
                             ok=False, attempt=attempt, is_fallback=is_fb, error=msg, task_id=task_id)
                break
            res.tokens_in += out.tokens_in or 0
            res.tokens_out += out.tokens_out or 0
            res.latency_ms += out.latency_ms
            problem = None
            data = None
            if schema is not None:
                try:
                    data = parse_json(out.text)
                    errs = validate_envelope(data, schema) if use_envelope else validate(data, schema)
                    problem = "；".join(errs[:6]) if errs else None
                except ValueError:
                    problem = "输出不是合法 JSON"
            usage.record(con, role=role, purpose=purpose, runtime="direct", provider_id=row["id"], model=model,
                         ok=problem is None, latency_ms=out.latency_ms, tokens_in=out.tokens_in, tokens_out=out.tokens_out,
                         cost_usd=out.cost_usd, attempt=attempt, is_fallback=is_fb, error=problem, task_id=task_id)
            if problem is None:
                res.ok, res.text = True, out.text
                if schema is not None and use_envelope:
                    res.status, res.data = data["status"], data["result"]
                    res.open_questions, res.flags = list(data["open_questions"]), list(data["flags"])
                else:
                    res.data = data
                res.provider_id, res.model, res.used_fallback = row["id"], model, is_fb
                return res
            res.errors.append(f"{model} 第 {attempt} 次：{problem}")
            messages = messages + [{"role": "assistant", "content": out.text},
                                   {"role": "user", "content": f"上面的输出不符合要求：{problem}。请只输出修正后的 JSON。"}]
    return res
