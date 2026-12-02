"""用户画像接口与页面（独立路由，由 server.py 挂载）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from eeeyse.features.profile import service as profile
from eeeyse.core.web import page, get_con, require_token

router = APIRouter()
DEFAULT_MODULE = "github-ai"


def _err(e: profile.ProfileError):
    raise HTTPException(400, str(e))


@router.get("/profile", response_class=HTMLResponse)
def profile_page():
    return page("profile.html")


@router.get("/api/profile")
def get_profile(module: str = DEFAULT_MODULE, con=Depends(get_con)):
    return profile.snapshot(con, module)


@router.get("/api/profile/tags")
def get_tags(module: str = DEFAULT_MODULE, con=Depends(get_con)):
    """画像标签（概览页等处展示用）。"""
    return profile.tags(con, module)


class LayerIn(BaseModel):
    values: dict = Field(default_factory=dict)


@router.put("/api/profile/{layer}", dependencies=[Depends(require_token)])
def save(layer: str, body: LayerIn, module: str = DEFAULT_MODULE, con=Depends(get_con)):
    try:
        n = profile.save_layer(con, layer, module, body.values)
    except profile.ProfileError as e:
        _err(e)
    return {"changed": n, **profile.snapshot(con, module)}


@router.get("/api/profile/questionnaire")
def get_questionnaire(layer: str, module: str = DEFAULT_MODULE, con=Depends(get_con)):
    """画像初始化的固定问答模板（含根据已保存画像的预填）。"""
    try:
        return profile.questionnaire(con, layer, module)
    except profile.ProfileError as e:
        _err(e)


class InterviewIn(BaseModel):
    layer: str
    answers: dict = Field(default_factory=dict)
    dry_run: bool = False


@router.post("/api/profile/interview", dependencies=[Depends(require_token)])
def submit_interview(body: InterviewIn, module: str = DEFAULT_MODULE, con=Depends(get_con)):
    """问答完成：dry_run=true 只返回汇总供确认；false 时保存。"""
    try:
        res = profile.interview(con, body.layer, module, body.answers, dry_run=body.dry_run)
    except profile.ProfileError as e:
        _err(e)
    return res if body.dry_run else {**res, **profile.snapshot(con, module)}


class ProposalIn(BaseModel):
    layer: str
    changes: list[dict] = Field(min_length=1, max_length=3)
    reason: str = Field(min_length=1, max_length=200)
    proposed_by: str = Field(max_length=40)


@router.post("/api/profile/proposals", dependencies=[Depends(require_token)])
def create_proposal(body: ProposalIn, module: str = DEFAULT_MODULE, con=Depends(get_con)):
    try:
        pid = profile.propose(con, body.layer, module, body.changes, body.reason, body.proposed_by)
    except profile.ProfileError as e:
        _err(e)
    return {"id": pid, **profile.snapshot(con, module)}


class DecideIn(BaseModel):
    approve: bool


@router.post("/api/profile/proposals/{pid}/decide", dependencies=[Depends(require_token)])
def decide(pid: int, body: DecideIn, module: str = DEFAULT_MODULE, con=Depends(get_con)):
    try:
        profile.decide(con, pid, body.approve)
    except profile.ProfileError as e:
        _err(e)
    return profile.snapshot(con, module)


@router.post("/api/profile/history/{hid}/rollback", dependencies=[Depends(require_token)])
def rollback(hid: int, module: str = DEFAULT_MODULE, con=Depends(get_con)):
    try:
        profile.rollback(con, hid)
    except profile.ProfileError as e:
        _err(e)
    return profile.snapshot(con, module)


@router.delete("/api/profile", dependencies=[Depends(require_token)])
def clear(module: str = DEFAULT_MODULE, con=Depends(get_con)):
    profile.clear_all(con)
    return profile.snapshot(con, module)
