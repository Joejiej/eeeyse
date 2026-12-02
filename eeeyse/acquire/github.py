"""GitHub API 适配器：认证、限流、候选池快照和 README；不依赖报告项目。"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from .categorize import categorize

TZ = timezone(timedelta(hours=8), "Asia/Shanghai")
API = "https://api.github.com"


class FetchError(RuntimeError):
    pass


class Client:
    def __init__(self, token: str):
        self.token = token
        self.last_request = 0.0

    def read(self, path: str, *, raw: bool = False) -> bytes:
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("GitHub API 路径无效")
        delay = 1 - (time.monotonic() - self.last_request)
        if delay > 0:
            time.sleep(delay)
        self.last_request = time.monotonic()
        headers = {"User-Agent": "eeeyse", "Authorization": f"Bearer {self.token}",
                   "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}
        try:
            with urllib.request.urlopen(urllib.request.Request(API + path, headers=headers), timeout=30) as response:
                limit = 60000 if raw else 4_000_000
                body = response.read(limit + 1)
                if len(body) > limit and not raw:
                    raise FetchError("GitHub 响应超过大小上限")
                return body[:limit]
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise FetchError("GitHub token 无效或已过期，请在设置页重新配置") from None
            if exc.code in (403, 429):
                raise FetchError("GitHub 请求被拒绝或限流，请检查 token 权限并稍后重试") from None
            if exc.code == 404:
                raise FetchError("仓库或 README 不存在，或当前 token 无权访问（HTTP 404）") from None
            raise FetchError(f"GitHub HTTP {exc.code}，稍后重试") from None
        except (OSError, TimeoutError):
            # 网络异常可能含代理 URL，日志只保留明确且不含凭据的说明。
            raise FetchError("GitHub 网络连接失败或超时，请检查网络后重试") from None

    def search(self, query: str) -> list[dict]:
        path = "/search/repositories?" + urllib.parse.urlencode(
            {"q": query + " is:public", "sort": "stars", "order": "desc", "per_page": 100})
        try:
            payload = json.loads(self.read(path))
            if payload.get("incomplete_results"):
                raise FetchError("GitHub 搜索结果不完整，本次不生成快照")
            return payload["items"]
        except (ValueError, KeyError, TypeError):
            raise FetchError("GitHub 搜索响应格式异常") from None

    def readme(self, name: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name) or ".." in name:
            raise FetchError("无效仓库名称")
        return self.read(f"/repos/{name}/readme", raw=True).decode("utf-8", "replace")


AI_TOPICS = {
    "llm", "llms", "ai", "ai-agent", "ai-agents", "agents", "agent", "agentic",
    "agentic-ai", "autonomous-agents", "multi-agent", "generative-ai", "genai",
    "rag", "retrieval-augmented-generation", "mcp", "model-context-protocol",
    "llmops", "prompt-engineering", "prompts", "chatbot", "chatgpt", "openai",
    "anthropic", "claude", "claude-code", "codex", "copilot", "gpt", "gpt-4",
    "llama", "mistral", "deep-learning", "machine-learning", "transformer",
    "transformers", "embeddings", "vector-database", "fine-tuning", "lora",
    "inference", "diffusion", "text-generation", "function-calling", "ai-tools",
    "ai-coding", "vibe-coding", "coding-agent", "browser-agent", "computer-use",
}

# 强 topic：单独出现即可判定为 AI 项目
STRONG_TOPICS = {
    "llm", "llms", "ai-agent", "ai-agents", "agentic-ai", "agents", "multi-agent",
    "rag", "retrieval-augmented-generation", "mcp", "model-context-protocol",
    "llmops", "prompt-engineering", "claude-code", "coding-agent", "browser-agent",
    "computer-use", "text-generation", "function-calling", "ai-coding", "vibe-coding",
    "vector-database", "embeddings", "fine-tuning", "lora", "inference",
}
# 弱 topic：需配合文本信号
WEAK_TOPICS = {
    "ai", "agent", "generative-ai", "genai", "machine-learning", "deep-learning",
    "openai", "anthropic", "claude", "chatgpt", "gpt", "llama", "mistral",
    "transformer", "transformers", "diffusion", "chatbot", "copilot", "prompts",
    "ai-tools", "ai-assistant", "prompt",
}
AI_TOPICS = STRONG_TOPICS | WEAK_TOPICS

# 词边界匹配，避免 "rage9" 命中 "rag"、"again" 命中 "ai"
STRONG_RE = re.compile(
    r"\b(llms?|gpt-?[345o]?|chatgpt|claude|codex|copilot|gemini|llama|mistral|qwen|deepseek)\b"
    r"|\b(ai|a\.i\.)[ -]?(agents?|agentic|powered|assistant|tools?|coding|native)\b"
    r"|\bagents?\b|\bagentic\b|\bmulti-agent\b|\bmcp\b|\brag\b|retrieval-augmented"
    r"|\bmodel context protocol\b|\bllmops\b|\bprompt engineering\b|\bfine-?tun"
    r"|\bvector (database|store|search)\b|\bembeddings?\b|\btransformers?\b"
    r"|\b(inference|diffusion) (engine|model|server)\b|\btext-generation\b"
    r"|\bgenerative ai\b|\bai-powered\b|\bneural network\b",
    re.I,
)
WEAK_RE = re.compile(r"\b(machine learning|deep learning|neural|chatbot|conversational ai)\b", re.I)

# 明显不是 AI 项目的领域词（除非同时命中强 topic）
BLOCK_RE = re.compile(
    r"\b(emulator|gta ?[56]|dlss|rom ?hack|repack|game (engine|mod)|cheat|rpg maker)\b", re.I
)

# 检索式：topic 为主，关键词为辅。每个 100 条。
QUERIES = [
    ("topic:llm", "topic"),
    ("topic:ai-agents", "topic"),
    ("topic:agent", "topic"),
    ("topic:generative-ai", "topic"),
    ("topic:rag", "topic"),
    ("topic:mcp", "topic"),
    ("topic:llmops", "topic"),
    ("topic:multi-agent", "topic"),
    ("llm in:name,description stars:>2000", "keyword"),
    ("\"ai agent\" in:description stars:>1000", "keyword"),
]

NEW_WINDOW_DAYS = 14


def is_ai_repo(item: dict, strict: bool = False) -> bool:
    """相关性判定。strict 用于增长榜，宁可漏掉不可误收。"""
    topics = {t.lower() for t in item.get("topics") or []}
    text = ((item.get("full_name") or "") + " " + (item.get("description") or ""))
    strong_topic = bool(topics & STRONG_TOPICS)
    if strong_topic:
        return True
    if BLOCK_RE.search(text) or BLOCK_RE.search(item.get("full_name") or ""):
        return False
    if STRONG_RE.search(text):
        return True
    return bool(not strict and topics & WEAK_TOPICS and WEAK_RE.search(text))


def slim(item: dict) -> dict:
    rec = {"full_name": item["full_name"], "url": item["html_url"],
           "description": (item.get("description") or "").strip(), "stars": item["stargazers_count"],
           "forks": item.get("forks_count", 0), "language": item.get("language"),
           "topics": item.get("topics") or [], "created_at": item.get("created_at"),
           "pushed_at": item.get("pushed_at"), "license": (item.get("license") or {}).get("spdx_id"),
           "homepage": item.get("homepage") or ""}
    rec["category"] = categorize(rec)
    return rec


def snapshot(client: Client, now: datetime, window_days: int = 14) -> dict:
    pool = {}
    for i, (query, _) in enumerate(QUERIES):
        if i:
            time.sleep(7)  # 搜索接口独立配额；保守限制在每分钟 10 次以内
        for item in client.search(query):
            if item.get("fork") or item.get("archived") or not is_ai_repo(item) or item["stargazers_count"] < 300:
                continue
            rec = slim(item)
            if rec["full_name"] not in pool or rec["stars"] > pool[rec["full_name"]]["stars"]:
                pool[rec["full_name"]] = rec
    if not pool:
        raise FetchError("GitHub 返回空候选池，本次不生成空快照")
    time.sleep(7)
    fresh = {}
    since = (now - timedelta(days=window_days)).date().isoformat()
    for item in client.search(f"created:>{since} stars:>100"):
        if item.get("fork") or item.get("archived") or not item.get("description") or not is_ai_repo(item, strict=True):
            continue
        rec = slim(item)
        created = datetime.fromisoformat(rec["created_at"].replace("Z", "+00:00"))
        age = max(1.0, (now - created).total_seconds() / 86400)
        rec.update(age_days=round(age, 2), stars_per_day=round(rec["stars"] / age, 1))
        fresh[rec["full_name"]] = rec
    return {"date": now.date().isoformat(), "captured_at": now.isoformat(), "universe_size": len(pool),
            "repos": sorted(pool.values(), key=lambda r: (-r["stars"], r["full_name"])),
            "fresh": sorted(fresh.values(), key=lambda r: -r["stars_per_day"])[:30]}
