"""工作任务自动构建的接口（独立路由，由 server.py 挂载）。

- 构建进度 / 重试 / 手动运行：本机页面使用，写操作需要会话令牌。
- 需求单与数据交付：给数据获取一侧使用，用需求单专用令牌（X-Eeeyse-Request-Token）认证；令牌明文只在发件箱文件里。
"""
from __future__ import annotations

import json

from eeeyse.core import jobs
from fastapi import APIRouter, Body, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from eeeyse.features.autopilot import service as autopilot
from eeeyse.data.intake import items as datareq
from eeeyse.features.autopilot import modules
from eeeyse.features.autopilot import pipeline
from eeeyse.features import workspace
from eeeyse.core.web import get_con, require_token

router = APIRouter()


def _ws(con, wid: str) -> None:
    if not workspace.exists(con, wid):
        raise HTTPException(404, f"没有工作任务 {wid}")


def _owner(con, wid: str) -> dict | None:
    r = con.execute("SELECT e.* FROM workspace_expert we JOIN expert e ON e.id = we.expert_id WHERE we.workspace_id=? AND we.is_owner=1",
                    (wid,)).fetchone()
    if not r:
        return None
    job = json.loads(r["job"] or "{}")
    return {"id": r["id"], "name": r["name"], "domain": r["domain"], "status": r["status"],
            "skills": json.loads(r["skills"] or "[]"), "final": job.get("final"), "decisions": job.get("decisions", []),
            "discussion": job.get("discussion", []), "has_persona": bool(job.get("persona"))}


@router.get("/api/workspaces/{wid}/build")
def build(wid: str, con=Depends(get_con)):
    _ws(con, wid)
    req = datareq.for_workspace(con, wid)
    return {"steps": autopilot.steps(con, wid), "summary": autopilot.summary(con, wid), "module": modules.current(con, wid),
            "request": req, "batches": datareq.batches(con, wid), "runs": pipeline.runs(con, wid, 5), "expert": _owner(con, wid)}


@router.post("/api/workspaces/{wid}/build/retry", dependencies=[Depends(require_token)])
def retry(wid: str, con=Depends(get_con)):
    _ws(con, wid)
    autopilot.retry(con, wid)
    autopilot.kick(wid)
    return {"steps": autopilot.steps(con, wid)}


@router.post("/api/workspaces/{wid}/run", dependencies=[Depends(require_token)])
def run_now(wid: str, con=Depends(get_con)):
    """手动跑一次每日流水线（后台执行，约数分钟）。"""
    _ws(con, wid)
    if not pipeline.latest_period(con, wid):
        raise HTTPException(400, "这个任务还没有可处理的数据")

    return {"started": jobs.submit(f"run-{wid}", lambda c: pipeline.daily(c, wid))}


# ---------------------------------------------------------------- 给数据获取一侧

@router.get("/api/requests")
def list_requests(con=Depends(get_con)):
    return {"requests": [{k: v for k, v in r.items() if k != "outbox_file"} for r in datareq.list_open(con)]}


@router.get("/api/requests/{rid}")
def get_request(rid: str, con=Depends(get_con)):
    try:
        r = datareq.get(con, rid)
    except datareq.RequestError as e:
        raise HTTPException(404, str(e)) from None
    return {k: v for k, v in r.items() if k != "outbox_file"}


def _auth(con, rid: str, token: str | None) -> dict:
    try:
        return datareq.check_token(con, rid, token)
    except PermissionError as e:
        raise HTTPException(403, str(e)) from None
    except datareq.RequestError as e:
        raise HTTPException(404 if "没有" in str(e) else 409, str(e)) from None


class StatusIn(BaseModel):
    status: str = Field(max_length=20)
    note: str = Field(default="", max_length=500)


@router.post("/api/requests/{rid}/status")
def report_status(rid: str, body: StatusIn, con=Depends(get_con),
                  x_eeeyse_request_token: str | None = Header(default=None)):
    req = _auth(con, rid, x_eeeyse_request_token)
    try:
        r = datareq.report_status(con, rid, body.status, body.note)
    except datareq.RequestError as e:
        raise HTTPException(400, str(e)) from None
    autopilot.kick(req["workspace_id"])
    return {"id": r["id"], "status": r["status"], "note": r["note"]}


@router.post("/api/inbox/{rid}")
def inbox(rid: str, batch: dict = Body(...), con=Depends(get_con),
          x_eeeyse_request_token: str | None = Header(default=None)):
    """推送交付一个批次（eeeyse.batch/1）。"""
    req = _auth(con, rid, x_eeeyse_request_token)
    return datareq.receive(con, req, batch, "push")      # 入库后发「批次已入库」事件，自动构建订阅后继续推进


# ---------------------------------------------------------------- 通用成果

@router.get("/api/w/{wid}/feed")
def feed(wid: str, period: str | None = None, con=Depends(get_con)):
    _ws(con, wid)
    try:
        return pipeline.feed(con, wid, period)
    except pipeline.PipelineError as e:
        raise HTTPException(404, str(e)) from None


@router.get("/api/w/{wid}/item")
def item(wid: str, key: str, con=Depends(get_con)):
    _ws(con, wid)
    try:
        return pipeline.item_detail(con, wid, key)
    except pipeline.PipelineError as e:
        raise HTTPException(404, str(e)) from None
