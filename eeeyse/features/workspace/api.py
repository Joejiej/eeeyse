"""工作任务接口与页面（独立路由，由 server.py 挂载）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from eeeyse.features.workspace import service as workspace
from eeeyse.core.web import page, get_con, require_token

router = APIRouter()


def _err(e: workspace.WorkspaceError):
    msg = str(e)
    raise HTTPException(404 if msg.startswith("没有工作任务") else 409 if "正在撰写" in msg else 400, msg) from None


@router.get("/", response_class=HTMLResponse)
def work_page():
    return page("work.html")


@router.get("/w/{wid}", response_class=HTMLResponse)
def task_page(wid: str):
    return page("task.html")


@router.get("/api/workspaces")
def list_workspaces(archived: bool = False, con=Depends(get_con)):
    return {"workspaces": workspace.list_all(con, archived), "experts": workspace.experts(con),
            "archived_count": con.execute("SELECT count(*) FROM workspace WHERE status='archived'").fetchone()[0]}


@router.get("/api/workspaces/intake")
def intake(con=Depends(get_con)):
    return {"questions": workspace.INTAKE, "experts": workspace.experts(con)}


@router.get("/api/workspaces/{wid}")
def get_workspace(wid: str, con=Depends(get_con)):
    try:
        return workspace.get(con, wid)
    except workspace.WorkspaceError as e:
        _err(e)


class CreateIn(BaseModel):
    answers: dict


@router.post("/api/workspaces", dependencies=[Depends(require_token)])
def create(body: CreateIn, con=Depends(get_con)):
    """保存需求问卷，建立任务草稿；随后调用 /charter 让主管撰写说明书。"""
    try:
        return workspace.create(con, body.answers)
    except workspace.WorkspaceError as e:
        _err(e)


class CharterIn(BaseModel):
    feedback: str = Field(default="", max_length=1000)


@router.post("/api/workspaces/{wid}/charter", dependencies=[Depends(require_token)])
def charter(wid: str, body: CharterIn, con=Depends(get_con)):
    """主管撰写（或按意见修改）任务说明书，约 30–90 秒。"""
    try:
        return workspace.draft_charter(con, wid, body.feedback)
    except workspace.WorkspaceError as e:
        _err(e)


class ConfirmIn(BaseModel):
    name: str | None = Field(default=None, max_length=24)
    expert: dict | None = None


@router.post("/api/workspaces/{wid}/confirm", dependencies=[Depends(require_token)])
def confirm(wid: str, body: ConfirmIn, con=Depends(get_con)):
    try:
        return workspace.confirm(con, wid, body.expert, body.name)
    except workspace.WorkspaceError as e:
        _err(e)


class ArchiveIn(BaseModel):
    archived: bool


@router.post("/api/workspaces/{wid}/archive", dependencies=[Depends(require_token)])
def archive(wid: str, body: ArchiveIn, con=Depends(get_con)):
    try:
        return workspace.archive(con, wid, body.archived)
    except workspace.WorkspaceError as e:
        _err(e)


@router.delete("/api/workspaces/{wid}", dependencies=[Depends(require_token)])
def delete(wid: str, con=Depends(get_con)):
    try:
        workspace.delete_draft(con, wid)
        return {"deleted": wid}
    except workspace.WorkspaceError as e:
        _err(e)
