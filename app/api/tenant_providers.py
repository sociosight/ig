from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.model_governance import governance_document
from app.api.provider_admin_route import ProviderAdminRoute
from app.auth.dependencies import get_db
from app.media.model_governance import ModelGovernanceError
from app.tenancy.context import TenantContext
from app.tenancy.dependencies import get_admin_tenant_context, require_same_origin_write
from app.tenancy.provider_configs import (
    provider_configuration_status,
    get_provider_config,
    list_provider_configs,
    provider_config_to_dict,
    set_provider_config,
)
from app.tenancy.provider_contracts import (
    CREDENTIAL_FIELDS, SETTING_FIELDS,
)
from app.tenancy.provider_schemas import TenantProviderConfigResponse, TenantProviderConfigUpdate


router = APIRouter(prefix="/tenant/providers", tags=["tenant-providers"], route_class=ProviderAdminRoute)


@router.get("", response_model=list[TenantProviderConfigResponse])
def read_provider_configs(
    context: TenantContext = Depends(get_admin_tenant_context),
    db: Session = Depends(get_db),
):
    return [provider_config_to_dict(row) for row in list_provider_configs(db, tenant_id=context.tenant.tenant_id)]


@router.get("/catalog")
def read_provider_catalog(
    context: TenantContext = Depends(get_admin_tenant_context),
    db: Session = Depends(get_db),
):
    tenant_id = context.tenant.tenant_id
    rows = {row.provider: row for row in list_provider_configs(db, tenant_id=tenant_id)}
    document = governance_document(db, tenant_id, rows=rows, include_unconfigured=True)
    for entry in document["providers"]:
        provider = entry["id"]
        row = rows.get(provider)
        required_supplied, locally_validated = provider_configuration_status(provider, row)
        safe = provider_config_to_dict(row)["config"] if row is not None else {}
        fields = SETTING_FIELDS.get(provider, ())
        entry.update(
            configured=row is not None,
            credentials_supplied=required_supplied,
            locally_validated=locally_validated,
            credential_fields=[asdict(field) for field in CREDENTIAL_FIELDS[provider]],
            setting_fields=[asdict(field) for field in fields],
            settings={field.name: safe[field.name] for field in fields if field.name in safe},
        )
    return document


@router.get("/{provider}", response_model=TenantProviderConfigResponse)
def read_provider_config(
    provider: str,
    context: TenantContext = Depends(get_admin_tenant_context),
    db: Session = Depends(get_db),
):
    config = get_provider_config(db, tenant_id=context.tenant.tenant_id, provider=provider)
    if config is None:
        raise HTTPException(404, "Provider configuration not found")
    return provider_config_to_dict(config)


@router.put("/{provider}", response_model=TenantProviderConfigResponse, dependencies=[Depends(require_same_origin_write)])
def update_provider_config(
    provider: str,
    request: TenantProviderConfigUpdate,
    context: TenantContext = Depends(get_admin_tenant_context),
    db: Session = Depends(get_db),
):
    credentials = None if request.credentials is None else {
        key: value.get_secret_value() for key, value in request.credentials.items()
    }
    try:
        config = set_provider_config(
            db, tenant_id=context.tenant.tenant_id, provider=provider,
            enabled=request.enabled, credentials=credentials, config=request.config,
            model_policies=request.model_policies, administrative=True,
            actor=getattr(context, "actor_user_id", None) or "tenant_admin",
        )
    except ModelGovernanceError as exc:
        raise HTTPException(400, str(exc)) from None
    return provider_config_to_dict(config)
