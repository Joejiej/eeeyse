"""Agent 运行层与用量监控的接口（独立路由，由 server.py 挂载）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from eeeyse.llm import settings
from eeeyse.llm import runner
from eeeyse.llm import usage
from eeeyse.core.web import get_con, require_token

router = APIRouter()


@router.get("/api/usage")
def get_usage(days: int = 7, con=Depends(get_con)):
    return usage.summary(con, days)


class AskIn(BaseModel):
    role: str = Field(max_length=40)
    prompt: str = Field(min_length=1, max_length=8000)
    system: str = Field(default="", max_length=8000)
    max_tokens: int = Field(default=800, ge=16, le=8000)
    module: str = Field(default="github-ai", max_length=40)


@router.post("/api/agents/ask", dependencies=[Depends(require_token)])
def ask(body: AskIn, con=Depends(get_con)):
    """用某个角色当前配置的模型真实调用一次（主模型失败自动换备用）。"""
    try:
        r = runner.run(con, body.role, body.prompt, system=body.system, max_tokens=body.max_tokens, purpose="ask",
                       module=body.module or None)
    except runner.RunError as e:
        raise HTTPException(400, str(e)) from None
    sent = runner.role_prompt(body.role) + body.system + body.prompt
    est = int(sum(1 if ord(ch) > 127 else 0.3 for ch in sent)) + 10      # 粗估：中文约 1 字 1 token，英文约 3–4 字 1 token
    return {"ok": r.ok, "text": r.text, "provider_id": r.provider_id, "model": r.model, "used_fallback": r.used_fallback,
            "sent_tokens_est": est,
            "tokens_in": r.tokens_in, "tokens_out": r.tokens_out, "latency_ms": r.latency_ms, "errors": r.errors}


class PresetsIn(BaseModel):
    groups: list[str] = Field(max_length=10)


@router.put("/api/providers/{pid}/presets", dependencies=[Depends(require_token)])
def put_presets(pid: str, body: PresetsIn, con=Depends(get_con)):
    settings.set_presets(con, pid, body.groups)
    return settings.snapshot(con)


@router.get("/api/roles/{role}/prompt")
def get_role_prompt(role: str):
    """查看某个角色调用时实际带上的系统提示词。"""
    if role not in settings.ROLE_IDS:
        raise HTTPException(404, f"没有角色 {role}")
    text = runner.role_prompt(role)
    return {"role": role, "prompt": text, "chars": len(text)}
