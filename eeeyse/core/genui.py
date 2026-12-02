"""生成式组件格式（L0）：模型输出的界面组件的 schema、白名单清洗、转纯文本。

群聊、概览、研讨室、热点、自动构建共用。组件类型：text、callout、stats、cards、table、tags、kv、list、actions。
"""
from __future__ import annotations

import json
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import Field

from eeeyse.core.outputs import Out, wire_schema


BLOCK_TYPES = ["text", "callout", "stats", "cards", "table", "tags", "kv", "list", "actions"]
class Block(Out):
    type: Literal["text", "callout", "stats", "cards", "table", "tags", "kv", "list", "actions"]
    text: str | None = None
    title: str | None = None
    tone: Literal["info", "warn", "success"] | None = None
    ordered: bool | None = None
    columns: list[str] | None = None
    rows: list[list] | None = None
    items: list | None = None


class Blocks(Out):
    blocks: Annotated[list[Block], Field(min_length=1, max_length=8)]


BLOCKS_SCHEMA = wire_schema(Blocks)        # 兼容旧名：提示词里的组件格式


LIM = {"text": 1200, "title": 80, "cell": 120, "tag": 24, "label": 40, "value": 160, "prompt": 300,
       "items": 8, "rows": 12, "cols": 6, "metrics": 4}


def clip(v, n: int) -> str:
    if v is None:
        return ""
    s = v if isinstance(v, str) else (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v))
    s = s.strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def _url(v) -> str | None:
    if not isinstance(v, str):
        return None
    u = v.strip()
    p = urlparse(u)
    return u[:300] if p.scheme in ("http", "https") and p.netloc else None


def _list(v) -> list:
    return v[:40] if isinstance(v, list) else []


def _strs(v, n_items: int, n_chars: int) -> list[str]:
    return [x for x in (clip(i, n_chars) for i in _list(v)) if x][:n_items]


def _pairs(v, n_items: int) -> list[dict]:
    return [{"label": clip(i.get("label"), LIM["label"]), "value": clip(i.get("value"), LIM["value"])}
            for i in _list(v) if isinstance(i, dict) and clip(i.get("label"), 1)][:n_items]


def _stat(i: dict) -> dict:
    st = {"label": clip(i["label"], LIM["label"]), "value": clip(i["value"], 24)}
    if clip(i.get("delta"), 1):
        st["delta"] = clip(i["delta"], 24)
    if clip(i.get("hint"), 1):
        st["hint"] = clip(i["hint"], 60)
    st["tone"] = i.get("tone") if i.get("tone") in ("up", "down", "flat") else "flat"
    return st


def _card(i) -> dict | None:
    if not isinstance(i, dict) or not clip(i.get("title"), 1):
        return None
    c = {"title": clip(i["title"], LIM["title"])}
    for k, n in (("subtitle", LIM["value"]), ("note", 400)):
        if clip(i.get(k), 1):
            c[k] = clip(i[k], n)
    if (u := _url(i.get("url"))):
        c["url"] = u
    if (tags := _strs(i.get("tags"), 5, LIM["tag"])):
        c["tags"] = tags
    if (ms := _pairs(i.get("metrics"), LIM["metrics"])):
        c["metrics"] = ms
    return c


def _action(i) -> dict | None:
    if not isinstance(i, dict):
        return None
    label, prompt = clip(i.get("label"), LIM["label"]), clip(i.get("prompt") or i.get("label"), LIM["prompt"])
    return {"label": label, "prompt": prompt} if label and prompt else None


def sanitize(blocks) -> list[dict]:
    """白名单清洗：只保留已知类型和字段，截断长度，空组件丢弃。"""
    out: list[dict] = []
    for b in (blocks if isinstance(blocks, list) else [])[:8]:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        nb: dict | None = None
        if t == "text" and clip(b.get("text"), 1):
            nb = {"type": t, "text": clip(b["text"], LIM["text"])}
        elif t == "callout" and (clip(b.get("text"), 1) or clip(b.get("title"), 1)):
            nb = {"type": t, "tone": b.get("tone") if b.get("tone") in ("info", "warn", "success") else "info",
                  "title": clip(b.get("title"), LIM["title"]), "text": clip(b.get("text"), 600)}
        elif t == "cards":
            items = [c for c in map(_card, _list(b.get("items"))) if c][:LIM["items"]]
            nb = {"type": t, "items": items} if items else None
        elif t == "table":
            cols = _strs(b.get("columns"), LIM["cols"], LIM["label"])
            rows = [[clip(c, LIM["cell"]) for c in r[:len(cols)]] + [""] * (len(cols) - len(r[:len(cols)]))
                    for r in (b.get("rows") or [])[:LIM["rows"]] if isinstance(r, list)] \
                if cols and isinstance(b.get("rows"), list) else []
            nb = {"type": t, "columns": cols, "rows": rows} if rows else None
        elif t == "tags":
            items = _strs(b.get("items"), 12, LIM["tag"])
            nb = {"type": t, "items": items} if items else None
        elif t == "stats":
            items = [_stat(i) for i in _list(b.get("items")) if isinstance(i, dict) and clip(i.get("label"), 1)
                     and clip(i.get("value"), 1)][:6]
            nb = {"type": t, "items": items} if items else None
        elif t == "kv":
            items = _pairs(b.get("items"), 10)
            nb = {"type": t, "items": items} if items else None
        elif t == "list":
            items = _strs(b.get("items"), 10, 300)
            nb = {"type": t, "ordered": bool(b.get("ordered")), "items": items} if items else None
        elif t == "actions":
            items = [a for a in map(_action, _list(b.get("items"))) if a][:3]
            nb = {"type": t, "items": items} if items else None
        if nb:
            if clip(b.get("title"), 1) and t in ("stats", "cards", "table", "tags", "kv", "list"):
                nb["title"] = clip(b["title"], LIM["title"])
            out.append(nb)
    return out


def blocks_text(blocks: list[dict]) -> str:
    """组件的纯文本摘要：用于聊天记录上下文与搜索。"""
    parts: list[str] = []
    for b in blocks:
        t = b["type"]
        if b.get("title") and t != "callout":
            parts.append(b["title"] + "：")
        if t == "text":
            parts.append(b["text"])
        elif t == "callout":
            parts.append("【" + (b["title"] or "提示") + "】" + b["text"])
        elif t == "cards":
            parts += ["· " + c["title"] + (" — " + c["subtitle"] if c.get("subtitle") else "")
                      + ("（" + "，".join(f"{m['label']} {m['value']}" for m in c.get("metrics", [])) + "）"
                         if c.get("metrics") else "") for c in b["items"]]
        elif t == "table":
            parts.append(" | ".join(b["columns"]))
            parts += [" | ".join(r) for r in b["rows"]]
        elif t in ("tags",):
            parts.append("、".join(b["items"]))
        elif t == "kv":
            parts += [f"{i['label']}：{i['value']}" for i in b["items"]]
        elif t == "stats":
            parts.append("；".join(f"{i['label']} {i['value']}" + (f"（{i['delta']}）" if i.get("delta") else "")
                                  for i in b["items"]))
        elif t == "list":
            parts += [f"{n + 1}. {x}" if b["ordered"] else f"· {x}" for n, x in enumerate(b["items"])]
        elif t == "actions":
            parts.append("（可追问：" + "；".join(a["label"] for a in b["items"]) + "）")
    return "\n".join(p for p in parts if p)
