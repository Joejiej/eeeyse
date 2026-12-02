"""模型服务商与角色模型配置。

- API Key 只存系统密钥库（keyring，服务名 eeeyse；macOS 钥匙串、Windows 凭据管理器），数据库只记末 4 位提示；
- 任何读取接口都不返回明文 Key；
- 「测试连接」只调用服务商的模型列表接口（不产生生成费用），顺带拉回可选模型。
"""
from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

import keyring

from eeeyse.llm import client as llm
from eeeyse.llm import usage
from eeeyse.core.db import event, now
from eeeyse.core.config import load

KEYRING_SERVICE = "eeeyse"


# ---------------------------------------------------------------- 目录

@dataclass(frozen=True)
class Kind:
    id: str
    label: str
    base_url: str
    api: str            # anthropic / openai_compat / gemini / ollama
    needs_key: bool = True
    note: str = ""


CATALOG: list[Kind] = [
    Kind("anthropic", "Anthropic", "https://api.anthropic.com", "anthropic"),
    Kind("openai", "OpenAI", "https://api.openai.com/v1", "openai_compat"),
    Kind("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "openai_compat"),
    Kind("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta", "gemini"),
    Kind("deepseek", "DeepSeek", "https://api.deepseek.com/v1", "openai_compat"),
    Kind("moonshot", "Moonshot（Kimi）", "https://api.moonshot.cn/v1", "openai_compat"),
    Kind("dashscope", "阿里云百炼（Qwen）", "https://dashscope.aliyuncs.com/compatible-mode/v1", "openai_compat"),
    Kind("zhipu", "智谱（GLM）", "https://open.bigmodel.cn/api/paas/v4", "openai_compat",
         note="部分账号的模型列表接口不可用，测试失败时可直接手填模型名"),
    Kind("ollama", "Ollama（本机）", "http://127.0.0.1:11434", "ollama", needs_key=False,
         note="本机模型，无需 Key；嵌入模型用它"),
]
CATALOG_BY_ID = {k.id: k for k in CATALOG}

ROLES = [
    # (role, 中文名, 运行时, 说明)
    ("concierge", "主管", "opencode", "对话入口、派活、问题升级、聘用与谈话"),
    ("steward", "数据管理", "opencode", "导入校验、去重、质量标记"),
    ("analyst", "分析", "opencode", "趋势、异动、故事线、分类判断"),
    ("editor", "编辑", "opencode", "速读卡与导语"),
    ("expert", "领域专家", "hermes", "把关、专家日评、专业问答、领域记忆"),
    ("reviewer", "审校", "opencode", "规范与数字溯源检查"),
    ("operator", "运维", "opencode", "体检、失败定位、成本"),
    ("architect", "模块架构师", "opencode", "起草与试跑新模块"),
    ("embedding", "嵌入模型", "ollama", "领域记忆向量化（P0 选定 qwen3-embedding:0.6b）"),
]
ROLE_IDS = {r[0] for r in ROLES}
CUSTOM_RE = re.compile(r"^custom-[a-z0-9-]{1,32}$")


class SettingsError(ValueError):
    pass


# ---------------------------------------------------------------- 系统密钥库

def _key_account(pid: str) -> str:
    return f"provider:{pid}"


def get_key(pid: str) -> str | None:
    """只给服务端内部使用（测试连接、Agent 适配层），绝不返回给前端。"""
    return keyring.get_password(KEYRING_SERVICE, _key_account(pid))


def _hint(key: str) -> str:
    return "…" + key[-4:] if len(key) >= 8 else "…" + "*" * min(len(key), 4)


# ---------------------------------------------------------------- 读

def _ensure(con: sqlite3.Connection) -> None:
    """首次使用时，把内置服务商与角色写入（不覆盖已有配置）。"""
    t = now()
    with con:
        for k in CATALOG:
            con.execute("INSERT OR IGNORE INTO provider(id,kind,label,base_url,enabled,presets,updated_at) VALUES (?,?,?,?,?,?,?)",
                        (k.id, k.api, k.label, k.base_url, 1 if k.id == "ollama" else 0,
                         "gpt" if k.id == "openai" else None, t))
        for role, _, runtime, _ in ROLES:
            con.execute("INSERT OR IGNORE INTO role_model(role,runtime,updated_at) VALUES (?,?,?)", (role, runtime, t))
        con.execute("UPDATE role_model SET provider_id='ollama', model='qwen3-embedding:0.6b' "
                    "WHERE role='embedding' AND provider_id IS NULL")


def _preset_table() -> dict:
    return load().model_presets


def _preset_models(presets: str | None) -> list[str]:
    table = _preset_table()
    out: list[str] = []
    for g in (presets or "").split(","):
        for m in table.get(g.strip(), []):
            if m not in out:
                out.append(m)
    return out


def set_presets(con: sqlite3.Connection, pid: str, groups: list[str]) -> None:
    """开关某服务商的模型预设组（如 ["gpt"]）。"""
    _provider(con, pid)
    table = _preset_table()
    bad = [g for g in groups if g not in table]
    if bad:
        raise SettingsError(f"没有这个预设组：{'、'.join(bad)}（可在 config.toml 的 [models.presets] 里添加）")
    with con:
        con.execute("UPDATE provider SET presets=?, updated_at=? WHERE id=?", (",".join(groups) or None, now(), pid))
        event(con, "settings.provider.presets", pid, groups=groups)


def snapshot(con: sqlite3.Connection) -> dict:
    """前端看到的全部配置。不含任何明文 Key。"""
    _ensure(con)
    providers = []
    for r in con.execute("SELECT * FROM provider ORDER BY rowid"):
        k = CATALOG_BY_ID.get(r["id"])
        providers.append({
            "id": r["id"], "kind": r["kind"], "label": r["label"], "base_url": r["base_url"],
            "enabled": bool(r["enabled"]), "custom": r["id"].startswith("custom-"),
            "needs_key": k.needs_key if k else True, "note": k.note if k else "",
            "key_set": r["key_hint"] is not None, "key_hint": r["key_hint"], "key_updated": r["key_updated"],
            "test": None if r["last_test_at"] is None else
            {"at": r["last_test_at"], "ok": bool(r["last_test_ok"]), "msg": r["last_test_msg"]},
            "models": sorted(set((json.loads(r["models_json"]) if r["models_json"] else [])
                                 + (json.loads(r["manual_models_json"]) if r["manual_models_json"] else [])
                                 + _preset_models(r["presets"]))),
            "manual_models": json.loads(r["manual_models_json"]) if r["manual_models_json"] else [],
            "presets": [x for x in (r["presets"] or "").split(",") if x],
            "preset_models": _preset_models(r["presets"]),
            "preset_groups": sorted(_preset_table()),
        })
    meta = {r[0]: r for r in ROLES}
    roles = []
    for r in con.execute("SELECT * FROM role_model"):
        m = meta.get(r["role"])
        if not m:
            continue
        roles.append({"role": r["role"], "name": m[1], "runtime": r["runtime"], "desc": m[3],
                      "provider_id": r["provider_id"], "model": r["model"],
                      "fallback_provider": r["fallback_provider"], "fallback_model": r["fallback_model"],
                      "daily_budget_usd": r["daily_budget_usd"]})
    roles.sort(key=lambda x: [r[0] for r in ROLES].index(x["role"]))
    return {"providers": providers, "roles": roles}


def _provider(con: sqlite3.Connection, pid: str) -> sqlite3.Row:
    _ensure(con)
    row = con.execute("SELECT * FROM provider WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise SettingsError(f"没有服务商 {pid}")
    return row


# ---------------------------------------------------------------- 写

def _check_url(url: str) -> str:
    if not (url or "").strip():
        raise SettingsError("请填写 Base URL")
    u = urllib.parse.urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        raise SettingsError("Base URL 必须是 http(s) 地址")
    if u.scheme == "http" and u.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise SettingsError("非本机地址必须用 https，避免 Key 明文传输")
    return url.strip().rstrip("/")


def _gen_id(con: sqlite3.Connection, label: str) -> str:
    """从名称生成 custom-xxx：取名称里的英文数字，没有就用 gw；重名加序号。"""
    base = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:24] or "gw"
    pid, n = f"custom-{base}", 2
    while con.execute("SELECT 1 FROM provider WHERE id=?", (pid,)).fetchone():
        pid, n = f"custom-{base}-{n}", n + 1
    return pid


def add_custom(con: sqlite3.Connection, pid: str | None, label: str, base_url: str) -> str:
    _ensure(con)
    label = (label or "").strip()
    if not label:
        raise SettingsError("请填写显示名称")
    pid = (pid or "").strip().lower() or _gen_id(con, label)
    if not pid.startswith("custom-"):
        pid = "custom-" + pid
    if not CUSTOM_RE.match(pid):
        raise SettingsError("自定义服务商 ID 需形如 custom-xxx（小写字母、数字、连字符）")
    if con.execute("SELECT 1 FROM provider WHERE id=?", (pid,)).fetchone():
        raise SettingsError(f"{pid} 已存在")
    with con:
        con.execute("INSERT INTO provider(id,kind,label,base_url,enabled,presets,updated_at) VALUES (?,?,?,?,1,?,?)",
                    (pid, "openai_compat", label[:40], _check_url(base_url),
                     "gpt" if "gpt" in _preset_table() else None, now()))
        event(con, "settings.provider.add", pid)
    return pid


def update_provider(con: sqlite3.Connection, pid: str, *, enabled: bool | None = None,
                    base_url: str | None = None, label: str | None = None) -> None:
    row = _provider(con, pid)
    sets, vals = [], []
    if enabled is not None:
        sets.append("enabled=?"), vals.append(1 if enabled else 0)
    if base_url is not None:
        sets.append("base_url=?"), vals.append(_check_url(base_url))
    if label is not None and row["id"].startswith("custom-"):
        sets.append("label=?"), vals.append(label.strip()[:40] or row["id"])
    if not sets:
        return
    with con:
        con.execute(f"UPDATE provider SET {', '.join(sets)}, updated_at=? WHERE id=?", (*vals, now(), pid))
        event(con, "settings.provider.update", pid, fields=[s.split("=")[0] for s in sets])


def set_key(con: sqlite3.Connection, pid: str, key: str) -> str:
    _provider(con, pid)
    key = key.strip()
    if len(key) < 8 or len(key) > 512 or any(c.isspace() for c in key):
        raise SettingsError("Key 格式不对（长度 8–512，不能含空白）")
    keyring.set_password(KEYRING_SERVICE, _key_account(pid), key)
    hint = _hint(key)
    with con:
        con.execute("UPDATE provider SET key_hint=?, key_updated=?, enabled=1, last_test_at=NULL, "
                    "last_test_ok=NULL, last_test_msg=NULL, updated_at=? WHERE id=?", (hint, now(), now(), pid))
        event(con, "settings.key.set", pid)        # 事件里不记 Key 本身
    return hint


def delete_key(con: sqlite3.Connection, pid: str) -> None:
    _provider(con, pid)
    with contextlib.suppress(keyring.errors.PasswordDeleteError):
        keyring.delete_password(KEYRING_SERVICE, _key_account(pid))
    with con:
        con.execute("UPDATE provider SET key_hint=NULL, key_updated=NULL, last_test_at=NULL, last_test_ok=NULL, "
                    "last_test_msg=NULL, models_json=NULL, updated_at=? WHERE id=?", (now(), pid))
        event(con, "settings.key.delete", pid)


MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}$")


def set_manual_models(con: sqlite3.Connection, pid: str, models: list[str]) -> list[str]:
    """覆盖设置某服务商的手动模型列表（去重、保持顺序）。"""
    _provider(con, pid)
    clean: list[str] = []
    for m in models:
        m = (m or "").strip()
        if not m:
            continue
        if not MODEL_ID_RE.match(m):
            raise SettingsError(f"模型名不合法：{m[:40]}（只能包含字母、数字和 . _ : / @ + -）")
        if m not in clean:
            clean.append(m)
    if len(clean) > 100:
        raise SettingsError("手动模型最多 100 个")
    with con:
        con.execute("UPDATE provider SET manual_models_json=?, updated_at=? WHERE id=?",
                    (json.dumps(clean) if clean else None, now(), pid))
        event(con, "settings.provider.models", pid, count=len(clean))
    return clean


def remove_custom(con: sqlite3.Connection, pid: str) -> None:
    if not pid.startswith("custom-"):
        raise SettingsError("内置服务商不能删除，可以关闭")
    delete_key(con, pid)
    with con:
        con.execute("UPDATE role_model SET provider_id=NULL, model=NULL WHERE provider_id=?", (pid,))
        con.execute("UPDATE role_model SET fallback_provider=NULL, fallback_model=NULL WHERE fallback_provider=?", (pid,))
        con.execute("DELETE FROM provider WHERE id=?", (pid,))
        event(con, "settings.provider.remove", pid)


def update_role(con: sqlite3.Connection, role: str, *, provider_id: str | None, model: str | None,
                fallback_provider: str | None = None, fallback_model: str | None = None,
                daily_budget_usd: float | None = None) -> None:
    _ensure(con)
    if role not in ROLE_IDS:
        raise SettingsError(f"没有角色 {role}")
    for pid in (provider_id, fallback_provider):
        if pid:
            _provider(con, pid)
    if role == "embedding" and provider_id and provider_id != "ollama":
        raise SettingsError("嵌入模型目前只支持本机 Ollama")
    clean = lambda s: (s or "").strip()[:120] or None
    if daily_budget_usd is not None and not (0 <= daily_budget_usd <= 10000):
        raise SettingsError("预算需在 0–10000 美元之间")
    with con:
        con.execute("UPDATE role_model SET provider_id=?, model=?, fallback_provider=?, fallback_model=?, "
                    "daily_budget_usd=?, updated_at=? WHERE role=?",
                    (provider_id or None, clean(model) if provider_id else None, fallback_provider or None,
                     clean(fallback_model) if fallback_provider else None, daily_budget_usd, now(), role))
        event(con, "settings.role.update", role, provider=provider_id, model=clean(model))


# ---------------------------------------------------------------- 测试连接

NotJSON = llm.NotJSON   # 与调用层共用同一个异常类型


def _get_json(url: str, headers: dict, timeout: float = 12) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "eeeyse-settings", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body, ctype = r.read(), (r.headers.get("Content-Type") or "").split(";")[0].strip()
    try:
        return json.loads(body)
    except ValueError:
        raise NotJSON(url, ctype or "未知类型") from None


def _list_models(kind: str, base: str, key: str | None) -> list[str]:
    if kind == "anthropic":
        d = _get_json(f"{base}/v1/models?limit=100", {"x-api-key": key or "", "anthropic-version": "2023-06-01"})
        return [m["id"] for m in d.get("data", [])]
    if kind == "gemini":
        d = _get_json(f"{base}/models?pageSize=200", {"x-goog-api-key": key or ""})
        return [m["name"].split("/", 1)[-1] for m in d.get("models", [])]
    if kind == "ollama":
        d = _get_json(f"{base}/api/tags", {})
        return [m["name"] for m in d.get("models", [])]
    d = _get_json(f"{base}/models", {"Authorization": f"Bearer {key}"} if key else {})
    return _model_ids(d)


def _model_ids(d) -> list[str]:
    """兼容常见的模型列表格式：{data:[{id}]}、{models:[...]}、[...]；元素可以是字符串或带 id/name/model 的对象。"""
    items = d if isinstance(d, list) else (d.get("data") or d.get("models") or d.get("result") or []) if isinstance(d, dict) else []
    if isinstance(items, dict):                       # {data: {models: [...]}}
        items = items.get("models") or items.get("data") or []
    out = []
    for m in items if isinstance(items, list) else []:
        if isinstance(m, str):
            out.append(m)
        elif isinstance(m, dict):
            v = m.get("id") or m.get("name") or m.get("model") or m.get("model_name")
            if isinstance(v, str):
                out.append(v.split("/", 1)[1] if v.startswith("models/") else v)
    return [x for x in out if x]


V_SUFFIX = re.compile(r"/v\d+[a-z]*$")


def _safe_msg(e: Exception, key: str | None) -> str:
    if isinstance(e, NotJSON):
        kind = "网页（HTML）" if "html" in e.ctype else e.ctype
        msg = f"接口返回的是{kind}而不是 JSON：Base URL 可能不对，OpenAI 兼容接口一般以 /v1 结尾"
    elif isinstance(e, urllib.error.HTTPError):
        msg = {401: "Key 无效或已过期（401）", 403: "无权限（403）", 404: "接口不存在（404），Base URL 可能不对",
               429: "请求过多或额度不足（429）"}.get(e.code, f"HTTP {e.code}")
    elif isinstance(e, urllib.error.URLError):
        msg = f"连不上：{e.reason}"
    else:
        msg = f"{type(e).__name__}: {e}"
    if key:
        msg = msg.replace(key, "…")
    return msg[:200]


def test_provider(con: sqlite3.Connection, pid: str) -> dict:
    row = _provider(con, pid)
    k = CATALOG_BY_ID.get(pid)
    needs_key = k.needs_key if k else True
    key = get_key(pid) if needs_key else None
    if needs_key and not key:
        raise SettingsError("先设置 API Key")
    base, fixed_base = row["base_url"], None
    try:
        try:
            models = _list_models(row["kind"], base, key)
        except (NotJSON, urllib.error.HTTPError) as first:
            # OpenAI 兼容接口漏写 /v1 很常见：同一主机上补 /v1 再试一次
            retry = row["kind"] == "openai_compat" and not V_SUFFIX.search(base) and (
                isinstance(first, NotJSON) or first.code == 404)
            if not retry:
                raise
            try:
                models = _list_models(row["kind"], base + "/v1", key)
            except Exception:  # noqa: BLE001 —— 补 /v1 也不行，报告原始错误
                raise first from None
            fixed_base = base + "/v1"
        models = sorted(set(models))
        ok, msg = True, (f"连接成功，可用模型 {len(models)} 个" if models else
                         "连接成功，但接口没有返回模型列表：可在卡片下方手动添加支持的模型")
        if fixed_base:
            msg += f"；Base URL 已自动修正为 {fixed_base}"
    except Exception as e:  # noqa: BLE001 —— 任何失败都转成可读信息
        models, ok, msg = None, False, _safe_msg(e, key)
    with con:
        if fixed_base:
            con.execute("UPDATE provider SET base_url=? WHERE id=?", (fixed_base, pid))
        con.execute("UPDATE provider SET last_test_at=?, last_test_ok=?, last_test_msg=?, "
                    "models_json=COALESCE(?, models_json), updated_at=? WHERE id=?",
                    (now(), 1 if ok else 0, msg, json.dumps(models) if models is not None else None, now(), pid))
        event(con, "settings.provider.test", pid, ok=ok, fixed_base=fixed_base)
    return {"ok": ok, "msg": msg, "models": models or [], "fixed_base": fixed_base}


# ---------------------------------------------------------------- 角色测试（真实调用一次）

PING = "Reply with the single word: OK"


def _ping(kind: str, base: str, key: str | None, model: str, embedding: bool) -> llm.ChatResult:
    """对一个模型发一条最短的请求。"""
    if kind == "ollama" and embedding:
        return llm.embed(base, model, "ping")
    return llm.chat(kind, base, key, model, [{"role": "user", "content": PING}], max_tokens=16)


def _role_msg(e: Exception, key: str | None) -> str:
    if isinstance(e, llm.LLMError) and e.http is not None:
        msg = _safe_msg(e.http, key) + (f" · {e.detail}" if e.detail else "")
    elif isinstance(e, urllib.error.HTTPError):
        detail = llm.http_detail(e)
        msg = _safe_msg(e, key) + (f" · {detail}" if detail else "")
    elif isinstance(e, TimeoutError) or "timed out" in str(e):
        msg = "超时（没有在规定时间内响应）"
    else:
        msg = _safe_msg(e, key)
    if key:
        msg = msg.replace(key, "…")
    return msg[:240]


def _test_one(con: sqlite3.Connection, role: str, pid: str | None, model: str | None, is_fallback: bool = False) -> dict:
    if not pid or not model:
        return {"ok": False, "msg": "未选择服务商或模型", "skipped": True}
    row = con.execute("SELECT * FROM provider WHERE id=?", (pid,)).fetchone()
    if row is None:
        return {"ok": False, "msg": f"服务商 {pid} 不存在"}
    if not row["enabled"]:
        return {"ok": False, "msg": f"服务商 {row['label']} 已关闭"}
    k = CATALOG_BY_ID.get(pid)
    key = get_key(pid) if (k.needs_key if k else True) else None
    if (k.needs_key if k else True) and not key:
        return {"ok": False, "msg": f"服务商 {row['label']} 没有设置 Key"}
    t0 = time.monotonic()
    runtime = "ollama" if row["kind"] == "ollama" else "direct"
    try:
        r = _ping(row["kind"], row["base_url"], key, model, embedding=(role == "embedding"))
        reply = re.sub(r"\s+", " ", r.text or "").strip()
        usage.record(con, role=role, purpose="role_test", runtime=runtime, provider_id=pid, model=model, ok=True,
                     latency_ms=r.latency_ms, tokens_in=r.tokens_in, tokens_out=r.tokens_out, cost_usd=r.cost_usd,
                     is_fallback=is_fallback)
        return {"ok": True, "latency_ms": r.latency_ms, "reply": reply[:60], "tokens_in": r.tokens_in, "tokens_out": r.tokens_out,
                "msg": f"{r.latency_ms} ms · " + (f"回复「{reply[:24]}」" if reply else "已响应（无文本输出）")}
    except Exception as e:  # noqa: BLE001
        msg = _role_msg(e, key)
        ms = int((time.monotonic() - t0) * 1000)
        usage.record(con, role=role, purpose="role_test", runtime=runtime, provider_id=pid, model=model, ok=False,
                     latency_ms=ms, is_fallback=is_fallback, error=msg)
        return {"ok": False, "latency_ms": ms, "msg": msg}


def test_role(con: sqlite3.Connection, role: str) -> dict:
    """测试一个角色的主模型与备用模型。每次会真实调用一次，消耗少量 token。"""
    _ensure(con)
    r = con.execute("SELECT * FROM role_model WHERE role=?", (role,)).fetchone()
    if r is None:
        raise SettingsError(f"没有角色 {role}")
    main = _test_one(con, role, r["provider_id"], r["model"])
    fb = _test_one(con, role, r["fallback_provider"], r["fallback_model"], is_fallback=True) if r["fallback_provider"] else None
    with con:
        event(con, "settings.role.test", role, ok=main["ok"], latency_ms=main.get("latency_ms"),
              fallback_ok=fb["ok"] if fb else None)
    return {"role": role, "main": main, "fallback": fb, "at": now()}


def test_all_roles(con_factory, roles: list[str] | None = None) -> list[dict]:
    """一键测试：已分配模型的角色并发测试（最多 4 个同时）。con_factory 为每个线程创建连接。"""
    con = con_factory()
    try:
        _ensure(con)
        rows = con.execute("SELECT role, provider_id, model FROM role_model").fetchall()
    finally:
        con.close()
    targets = [x["role"] for x in rows if x["provider_id"] and x["model"] and (roles is None or x["role"] in roles)]

    def run(role: str) -> dict:
        c = con_factory()
        try:
            return test_role(c, role)
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run, targets))
    order = [r[0] for r in ROLES]
    return sorted(results, key=lambda x: order.index(x["role"]))
