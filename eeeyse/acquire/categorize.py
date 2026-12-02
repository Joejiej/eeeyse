#!/usr/bin/env python3
"""把仓库分成三类：模型领域 / Agent·工具 / AI 相关。

判定顺序（分数制）：
  1. 命中「模型」信号（多模态、推理、训练、语音、图像/视频生成…）优先；
  2. 其次是「Agent / 工具」信号（agent、mcp、skill、rag、harness…）；
  3. 都不强命中时归为「AI 相关」（AI 是增强项、主业务在别处）。
人工分类覆盖由接入层应用；本模块只产生初始分类。
"""
from __future__ import annotations

import re

MODEL_TOPICS = {
    "multimodal", "multimodal-llm", "vision-language-model", "vlm", "diffusion",
    "diffusion-models", "text-to-image", "text-to-video", "image-generation",
    "video-generation", "tts", "text-to-speech", "speech-recognition", "asr",
    "whisper", "ocr", "embeddings", "embedding", "inference", "inference-engine",
    "vllm", "sglang", "llama-cpp", "quantization", "fine-tuning", "lora",
    "model-serving", "training", "transformers", "deep-learning", "neural-network",
    "stable-diffusion", "comfyui", "vision", "speech", "audio", "llm",
}
MODEL_RE = re.compile(
    r"\b(multimodal|vision[- ]language|vlm|diffusion|text-to-(image|video|speech)|"
    r"image (generation|model)|video (generation|model)|tts|speech|asr|whisper|ocr|"
    r"embedding|inference|quantiz|fine-?tun|training|model serving|weights|"
    r"llama\.cpp|vllm|sglang|transformer|neural|\bllms?\b)\b", re.I)

AGENT_TOPICS = {
    "ai-agents", "ai-agent", "agent", "agents", "agentic-ai", "agent-framework",
    "mcp", "model-context-protocol", "mcp-server", "rag", "skills", "agent-skills",
    "claude-code", "codex", "copilot", "coding-agent", "browser-agent",
    "computer-use", "harness", "multi-agent", "prompt-engineering", "memory",
    "llmops", "tool-use", "function-calling", "autogpt", "autonomous-agents",
}
AGENT_RE = re.compile(
    r"\b(agent|agents|agentic|mcp|model context protocol|rag|retrieval|skill|skills|"
    r"harness|copilot|claude code|codex|cursor|browser automation|computer use|"
    r"tool use|function calling|prompt|memory|orchestrat|workflow automation for agents)\b",
    re.I)

SEMI_TOPICS = {"awesome", "awesome-list", "awesome-lists", "curated-list", "tutorial",
               "tutorials", "course", "courses", "guide", "guides", "interview",
               "workflow-automation", "no-code", "low-code", "automation-platform",
               "prompt-library", "prompts", "learning-resources", "book", "roadmap"}

SEMI_RE = re.compile(
    r"\b(workflow automation|no-?code|low-?code|automation platform|awesome|"
    r"curated list|course|tutorial|interview|guide|roadmap|book|clipping|video edit|"
    r"marketing|seo|sales|security scanner|vulnerabilit|detection rules|threat|"
    r"diagram|chart|spreadsheet|note|email|crm|invoic|bookkeeping|math|proof|"
    r"game art|pixel art|sprite|chat (ui|demo|frontend)|dashboard|testing)\b", re.I)

MODEL_STRONG = {"multimodal", "diffusion", "text-to-image", "text-to-video", "tts",
                "speech-recognition", "asr", "whisper", "ocr", "vision-language-model",
                "vlm", "inference-engine", "vllm", "sglang", "quantization", "fine-tuning",
                "model-serving", "training", "embeddings", "stable-diffusion", "comfyui"}
AGENT_STRONG = {"ai-agents", "ai-agent", "agent-framework", "mcp", "model-context-protocol",
                "mcp-server", "agent-skills", "claude-code", "codex", "coding-agent",
                "browser-agent", "computer-use", "harness", "multi-agent", "skills"}


def categorize(repo: dict, overrides: dict | None = None) -> str:
    name = repo["full_name"]
    if overrides and name in overrides:
        return overrides[name]

    topics = {t.lower() for t in (repo.get("topics") or [])}
    text = f"{name} {repo.get('description') or ''}"

    m = 2 * len(topics & MODEL_TOPICS) + len(MODEL_RE.findall(text))
    a = 2 * len(topics & AGENT_TOPICS) + len(AGENT_RE.findall(text))
    s = 2 * len(topics & SEMI_TOPICS) + len(SEMI_RE.findall(text))

    # 内容型 / 平台型：即便挂了 agent 标签，也先归「AI 相关」
    if (topics & SEMI_TOPICS) or (s >= 3 and not topics & MODEL_STRONG):
        return "semi"
    # 强信号直接定档，避免「agent 工具里带 llm 字样」被误判为模型
    if topics & AGENT_STRONG and not topics & (MODEL_STRONG - {"llm"}):
        return "agent"
    if topics & MODEL_STRONG and not topics & AGENT_STRONG:
        return "model"

    best = max(m, a, s)
    if best == 0:
        return "semi"
    if a == best and a >= m:
        return "agent"
    if m == best:
        return "model"
    return "semi"


LABELS = {"model": "模型领域", "agent": "Agent / 工具", "semi": "AI 相关"}
