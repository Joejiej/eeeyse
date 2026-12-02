"""工作任务的成果接口：日报、周报、月报、项目详情、专家日评（独立路由，由 server.py 挂载）。

目前只有挂接了 GitHub 数据模块的任务（1 号任务）有这些成果；其他任务返回 404。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from eeeyse.features.daily import report
from eeeyse.features.daily import review
from eeeyse.features import workspace
from eeeyse.core.web import get_con, require_token

router = APIRouter()


def _check(con, wid: str) -> None:
    if not workspace.exists(con, wid):
        raise HTTPException(404, f"没有工作任务 {wid}")
    if workspace.data_module(con, wid) != report.MODULE:
        raise HTTPException(404, "这个任务还没有日报数据")


def _run(fn, *a):
    try:
        return fn(*a)
    except report.ReportError as e:
        raise HTTPException(404, str(e)) from None


@router.get("/api/w/{wid}/daily")
def daily(wid: str, day: str | None = None, con=Depends(get_con)):
    _check(con, wid)
    return _run(report.daily, con, day)


@router.get("/api/w/{wid}/periods")
def periods(wid: str, con=Depends(get_con)):
    _check(con, wid)
    return _run(report.period_index, con)


@router.get("/api/w/{wid}/period/{key}")
def period(wid: str, key: str, con=Depends(get_con)):
    _check(con, wid)
    return _run(report.period, con, key)


@router.get("/api/w/{wid}/repo")
def repo(wid: str, name: str, con=Depends(get_con)):
    _check(con, wid)
    d = _run(report.repo, con, name)
    d["reviews"] = review.history(con, wid, name)
    return d


def _check_any(con, wid: str) -> None:
    """专家日评：1 号任务（GitHub 数据）或通用模块里已有数据的任务。"""
    if not workspace.exists(con, wid):
        raise HTTPException(404, f"没有工作任务 {wid}")
    if not workspace.has_data(con, wid):
        raise HTTPException(404, "这个任务还没有数据")


@router.get("/api/w/{wid}/review")
def get_review(wid: str, con=Depends(get_con)):
    _check_any(con, wid)
    return review.state(con, wid)


@router.post("/api/w/{wid}/review/generate", dependencies=[Depends(require_token)])
def gen_review(wid: str, con=Depends(get_con)):
    """让任务的主责专家写今天的专家日评（约 1–3 分钟）。"""
    _check_any(con, wid)
    try:
        return {"ok": True, "current": review.generate(con, wid)}
    except review.ReviewError as e:
        raise HTTPException(409 if "正在写" in str(e) else 400, str(e)) from None
    except report.ReportError as e:                      # 还没有快照等：与日报接口一致返回 404
        raise HTTPException(404, str(e)) from None
