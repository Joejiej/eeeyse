"""采集插件路由：来源、证据、凭据与每日更新状态。"""
from dataclasses import asdict
from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, SecretStr

from eeeyse.core import config
from eeeyse.core.web import get_con, require_token
from . import catalog, collect, credentials, daily

router = APIRouter()
_trigger: Callable[..., bool] = lambda **kwargs: False


def register_trigger(callback: Callable[..., bool]) -> None:
    global _trigger
    _trigger = callback


class AcquireIn(BaseModel):
    source: str | None = Field(default=None, max_length=40)


class GitHubKey(BaseModel):
    token: SecretStr


@router.get("/api/sources")
def sources(con=Depends(get_con)):
    return {"sources": collect.health(con), "recent": collect.recent(con),
            "catalog": [asdict(s) for s in catalog.SOURCE_CATALOG], "daily": daily.status(config.load())}


@router.get("/api/acquire/catalog")
def source_catalog():
    return {"catalog": [asdict(s) for s in catalog.SOURCE_CATALOG]}


@router.get("/api/evidence")
def evidence(q: str = "", limit: int = 20, source: str | None = None, con=Depends(get_con)):
    return {"items": collect.search(con, config.load(), q, limit=max(1, min(limit, 100)), source=source)}


@router.post("/api/acquire/run", dependencies=[Depends(require_token)])
def run(body: AcquireIn, con=Depends(get_con)):
    result = collect.run(con, config.load(), only=body.source)
    return {"result": result, "sources": collect.health(con)}


@router.get("/api/acquire/github")
def github_status():
    return {**credentials.status(), "daily": daily.status(config.load())}


@router.put("/api/acquire/github/token", dependencies=[Depends(require_token)])
def set_github_key(body: GitHubKey):
    try:
        result = credentials.set_token(body.token.get_secret_value())
    except credentials.CredentialError as exc:
        raise HTTPException(400, str(exc)) from None
    _trigger(startup=True)
    return {**result, "daily": daily.status(config.load())}


@router.delete("/api/acquire/github/token", dependencies=[Depends(require_token)])
def delete_github_key():
    try:
        return credentials.delete_token()
    except credentials.CredentialError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/api/acquire/github/run", dependencies=[Depends(require_token)])
def run_github():
    return {"submitted": _trigger(startup=True), "daily": daily.status(config.load())}
