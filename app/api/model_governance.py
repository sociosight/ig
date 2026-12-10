"""Narrow, credential-free tenant policy edits over the local technical catalog."""
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.provider_admin_route import ProviderAdminRoute
from app.auth.dependencies import get_db
from app.tenancy.dependencies import get_admin_tenant_context, require_same_origin_write
from app.db.models import TenantProviderConfig
from app.media.capabilities import media_capabilities
from app.media.model_governance import ModelGovernanceError
from app.tenancy.provider_configs import ProviderNotConfiguredError, set_provider_config
from app.text.models import PROVIDER as TEXT_PROVIDER, tenant_text_models

router = APIRouter(prefix="/tenant/model-governance", tags=["tenant-model-governance"], route_class=ProviderAdminRoute)


def governance_document(db, tenant_id, *, rows=None, include_unconfigured=False):
    if rows is None:
        rows = {row.provider: row for row in db.scalars(select(TenantProviderConfig).where(TenantProviderConfig.tenant_id == tenant_id))}
    catalog = media_capabilities(db, tenant_id=tenant_id, configurations=rows)
    providers = {}
    for media in catalog.media_types:
        for provider in media.providers:
            row = rows.get(provider.id)
            if row is None and not include_unconfigured:
                continue
            config = row.config_json if row is not None and isinstance(row.config_json, dict) else {}
            restrictions = config.get("enabled_models", {})
            entry = providers.setdefault(provider.id, {"id": provider.id, "display_name": provider.display_name,
                "enabled": bool(row and row.enabled), "has_credentials": bool(row and row.encrypted_credentials), "media": []})
            defaults = config.get("default_models", {})
            explicit = defaults.get(media.id) if isinstance(defaults, dict) and media.id in defaults else config.get("default_model") if media.id == "image" else None
            if not isinstance(explicit, str) or explicit not in {model.id for model in provider.models}:
                explicit = None
            entry["media"].append({"media_type": media.id, "default_override": explicit,
                "restricted": isinstance(restrictions, dict) and media.id in restrictions,
                "default_model": provider.default_model, "configuration_error": provider.configuration_error,
                "models": [model.model_dump(mode="json") for model in provider.models]})
    if TEXT_PROVIDER in providers:
        text = tenant_text_models(rows.get(TEXT_PROVIDER))
        discovery = text.discovery()
        providers[TEXT_PROVIDER]["media"].append({
            "media_type": "text", "default_override": text.default.model if text.default else None,
            "default_model": discovery["default_model"], "restricted": True,
            "configuration_error": text.configuration_error, "models": [
                {
                    **model,
                    "known": True, "supported": model["eligibility"]["compatible"] and model["eligibility"]["available"],
                    "available": model["eligibility"]["available"], "usable": model["eligibility"]["eligible"],
                }
                for model in discovery["models"]
            ],
        })
    return {"providers": list(providers.values())}


@router.get("")
def read_governance(context=Depends(get_admin_tenant_context), db: Session = Depends(get_db)):
    return governance_document(db, context.tenant.tenant_id)


class ModelPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    media_type: Literal["image", "video", "audio", "text"]
    enabled_models: list[str] | None = Field(default=None, max_length=100)
    default_model: str | None = Field(default=None, max_length=200)


@router.patch("/{provider}", dependencies=[Depends(require_same_origin_write)])
def update_governance(provider: str, body: ModelPolicyUpdate,
                      context=Depends(get_admin_tenant_context), db: Session = Depends(get_db)):
    try:
        set_provider_config(
            db, tenant_id=context.tenant.tenant_id, provider=provider, enabled=None,
            model_policies={body.media_type: body}, require_existing=True,
            actor=getattr(context, "actor_user_id", None) or "tenant_admin",
        )
    except ProviderNotConfiguredError as exc:
        raise HTTPException(404, str(exc)) from None
    except ModelGovernanceError as exc:
        raise HTTPException(400, str(exc)) from None
    return governance_document(db, context.tenant.tenant_id)
