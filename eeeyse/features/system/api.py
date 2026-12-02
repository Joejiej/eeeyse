"""系统页与设置页的接口：健康检查、概览、服务商与密钥、角色模型。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from eeeyse.core import config
from eeeyse.core.db import new_con
from eeeyse.core.web import get_con, page, require_token
from eeeyse.features.system import doctor, overview
from eeeyse.llm import settings

router = APIRouter()


@router.get("/system", response_class=HTMLResponse)
def index_page():
    return page("index.html")


@router.get("/settings", response_class=HTMLResponse)
def settings_page():
    return page("settings.html")


class CustomIn(BaseModel):
    id: str | None = Field(default=None, max_length=40)
    label: str = Field(max_length=40)
    base_url: str = Field(max_length=300)


class ProviderPatch(BaseModel):
    enabled: bool | None = None
    base_url: str | None = Field(default=None, max_length=300)
    label: str | None = Field(default=None, max_length=40)


class KeyIn(BaseModel):
    key: str = Field(max_length=512)


class RoleIn(BaseModel):
    provider_id: str | None = None
    model: str | None = Field(default=None, max_length=120)
    fallback_provider: str | None = None
    fallback_model: str | None = Field(default=None, max_length=120)
    daily_budget_usd: float | None = None


@router.get("/api/health")
def health():
    return {"ok": True, "version": __import__("eeeyse").__version__}


@router.get("/api/setup")
def get_setup(con=Depends(get_con)):
    """页面顶部的配置引导：面对用户的角色是否都有可用模型。"""
    return doctor.setup_status(con)


@router.get("/api/overview")
def get_overview(con=Depends(get_con)):
    return overview.build(con, config.load())


@router.get("/api/settings")
def get_settings(con=Depends(get_con)):
    return settings.snapshot(con)


@router.post("/api/providers", dependencies=[Depends(require_token)])
def add_provider(body: CustomIn, con=Depends(get_con)):
    pid = settings.add_custom(con, body.id, body.label, body.base_url)
    return {"added": pid, **settings.snapshot(con)}


@router.patch("/api/providers/{pid}", dependencies=[Depends(require_token)])
def patch_provider(pid: str, body: ProviderPatch, con=Depends(get_con)):
    settings.update_provider(con, pid, enabled=body.enabled, base_url=body.base_url, label=body.label)
    return settings.snapshot(con)


@router.delete("/api/providers/{pid}", dependencies=[Depends(require_token)])
def delete_provider(pid: str, con=Depends(get_con)):
    settings.remove_custom(con, pid)
    return settings.snapshot(con)


@router.put("/api/providers/{pid}/key", dependencies=[Depends(require_token)])
def put_key(pid: str, body: KeyIn, con=Depends(get_con)):
    settings.set_key(con, pid, body.key)
    return settings.snapshot(con)


@router.delete("/api/providers/{pid}/key", dependencies=[Depends(require_token)])
def del_key(pid: str, con=Depends(get_con)):
    settings.delete_key(con, pid)
    return settings.snapshot(con)


class ModelsIn(BaseModel):
    models: list[str] = Field(max_length=100)


@router.put("/api/providers/{pid}/models", dependencies=[Depends(require_token)])
def put_models(pid: str, body: ModelsIn, con=Depends(get_con)):
    settings.set_manual_models(con, pid, body.models)
    return settings.snapshot(con)


@router.post("/api/providers/{pid}/test", dependencies=[Depends(require_token)])
def test_provider(pid: str, con=Depends(get_con)):
    result = settings.test_provider(con, pid)
    return {"result": result, **settings.snapshot(con)}


class TestAllIn(BaseModel):
    roles: list[str] | None = None


@router.post("/api/roles/test", dependencies=[Depends(require_token)])
def test_all_roles(body: TestAllIn | None = None):
    """一键测试所有已分配模型的角色（真实调用，每个角色一条极短请求）。"""
    return {"results": settings.test_all_roles(new_con, body.roles if body else None)}


@router.post("/api/roles/{role}/test", dependencies=[Depends(require_token)])
def test_role(role: str, con=Depends(get_con)):
    return settings.test_role(con, role)


@router.put("/api/roles/{role}", dependencies=[Depends(require_token)])
def put_role(role: str, body: RoleIn, con=Depends(get_con)):
    settings.update_role(con, role, provider_id=body.provider_id, model=body.model,
                         fallback_provider=body.fallback_provider, fallback_model=body.fallback_model,
                         daily_budget_usd=body.daily_budget_usd)
    return settings.snapshot(con)
