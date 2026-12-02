"""统一的模型调用：OpenAI 兼容 / Anthropic / Gemini / Ollama。

只负责「发一次请求、拿回文本与用量」；选模型、重试、记录用量在 runner / usage。
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

TIMEOUT = 90


class NotJSON(Exception):
    """接口返回的不是 JSON（常见原因：Base URL 指向了网站首页而不是 API）。"""

    def __init__(self, url: str, ctype: str):
        super().__init__(url)
        self.url, self.ctype = url, ctype


class LLMError(Exception):
    """带服务商说明的调用失败。"""

    def __init__(self, http: urllib.error.HTTPError | None, detail: str):
        super().__init__(detail)
        self.http, self.detail = http, detail


@dataclass
class ChatResult:
    text: str
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: float | None = None
    latency_ms: int = 0
    raw: dict = field(default_factory=dict, repr=False)


def post_json(url: str, headers: dict, body: dict, timeout: float = TIMEOUT) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"User-Agent": "eeeyse", "Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw, ctype = r.read(), (r.headers.get("Content-Type") or "").split(";")[0].strip()
    try:
        return json.loads(raw)
    except ValueError:
        raise NotJSON(url, ctype or "未知类型") from None


def http_detail(e: urllib.error.HTTPError) -> str:
    try:
        d = json.loads(e.read() or b"{}")
        err = d.get("error") if isinstance(d, dict) else None
        if isinstance(err, dict):
            return str(err.get("message") or err.get("type") or "")[:200]
        if isinstance(err, str):
            return err[:200]
        return str(d.get("message") or d.get("detail") or "")[:200]
    except Exception:  # noqa: BLE001
        return ""


def chat(kind: str, base: str, key: str | None, model: str, messages: list[dict], *,
         max_tokens: int = 1024, json_mode: bool = False, timeout: float = TIMEOUT) -> ChatResult:
    """messages: [{"role": "system"|"user"|"assistant", "content": str}]"""
    t0 = time.monotonic()
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    convo = [m for m in messages if m["role"] != "system"]

    if kind == "anthropic":
        body = {"model": model, "max_tokens": max_tokens, "messages": convo}
        if system:
            body["system"] = system
        d = post_json(f"{base}/v1/messages", {"x-api-key": key or "", "anthropic-version": "2023-06-01"}, body, timeout=timeout)
        u = d.get("usage") or {}
        text = "".join(b.get("text", "") for b in d.get("content", []) if isinstance(b, dict))
        res = ChatResult(text, u.get("input_tokens"), u.get("output_tokens"), raw=d)
    elif kind == "gemini":
        body = {"contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                             for m in convo],
                "generationConfig": {"maxOutputTokens": max_tokens,
                                     **({"responseMimeType": "application/json"} if json_mode else {})}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        d = post_json(f"{base}/models/{urllib.parse.quote(model, safe='')}:generateContent", {"x-goog-api-key": key or ""}, body, timeout=timeout)
        parts = (((d.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
        u = d.get("usageMetadata") or {}
        res = ChatResult("".join(p.get("text", "") for p in parts), u.get("promptTokenCount"), u.get("candidatesTokenCount"), raw=d)
    elif kind == "ollama":
        body = {"model": model, "stream": False, "messages": messages, **({"format": "json"} if json_mode else {})}
        d = post_json(f"{base}/api/chat", {}, body, timeout=timeout)
        res = ChatResult((d.get("message") or {}).get("content", ""), d.get("prompt_eval_count"), d.get("eval_count"), raw=d)
    else:  # OpenAI 兼容
        url, hdr = f"{base}/chat/completions", ({"Authorization": f"Bearer {key}"} if key else {})
        body = {"model": model, "messages": messages, "max_tokens": max_tokens}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            d = post_json(url, hdr, body, timeout=timeout)
        except urllib.error.HTTPError as e:
            detail = http_detail(e)
            if e.code != 400:
                raise LLMError(e, detail) from None
            # 新一代模型只认 max_completion_tokens；部分网关不支持 response_format：按说明调整后重试一次
            if "max_tokens" in detail or "max_completion_tokens" in detail:
                body.pop("max_tokens", None)
                body["max_completion_tokens"] = max(max_tokens, 64)
            elif "response_format" in detail and json_mode:
                body.pop("response_format", None)
            else:
                raise LLMError(e, detail) from None
            try:
                d = post_json(url, hdr, body, timeout=timeout)
            except urllib.error.HTTPError as e2:
                raise LLMError(e2, http_detail(e2)) from None
        choice = (d.get("choices") or [{}])[0]
        u = d.get("usage") or {}
        cost = u.get("cost") if isinstance(u.get("cost"), (int, float)) else None
        res = ChatResult(((choice.get("message") or {}).get("content") or ""), u.get("prompt_tokens"),
                         u.get("completion_tokens"), cost_usd=cost, raw=d)
    res.latency_ms = int((time.monotonic() - t0) * 1000)
    return res


def embed(base: str, model: str, text: str, timeout: float = TIMEOUT) -> ChatResult:
    """本机 Ollama 嵌入。"""
    t0 = time.monotonic()
    d = post_json(f"{base}/api/embed", {}, {"model": model, "input": text}, timeout=timeout)
    return ChatResult(f"向量维度 {len(d['embeddings'][0])}", d.get("prompt_eval_count"), None,
                      latency_ms=int((time.monotonic() - t0) * 1000), raw={"dims": len(d["embeddings"][0])})
