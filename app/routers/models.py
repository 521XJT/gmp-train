# -*- coding: utf-8 -*-
"""模型接入配置接口：仅管理员可用。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..security import require_roles
from ..services import model_gateway

router = APIRouter(prefix="/api/models", tags=["models"])


class ProviderIn(BaseModel):
    provider_id: str
    base_url: str = ""
    model: str = ""
    api_key: str = ""


class ActiveIn(BaseModel):
    provider_id: str


class TestIn(BaseModel):
    provider_id: str = ""


@router.get("")
def list_models(user: dict = Depends(require_roles("admin"))):
    return model_gateway.list_providers()


@router.post("/config")
def save_config(body: ProviderIn, user: dict = Depends(require_roles("admin"))):
    try:
        return model_gateway.save_provider(body.provider_id, body.base_url, body.model, body.api_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/active")
def set_active(body: ActiveIn, user: dict = Depends(require_roles("admin"))):
    try:
        return model_gateway.set_active(body.provider_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/test")
def test_connection(body: TestIn, user: dict = Depends(require_roles("admin"))):
    return model_gateway.test_provider(body.provider_id or None)