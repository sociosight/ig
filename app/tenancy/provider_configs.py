import logging

from cryptography.fernet import InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Tenant, TenantProviderConfig
from app.media.model_governance import (
    ModelGovernanceError, apply_model_policy, provider_adapters, registered_model, validate_provider_model_config,
)
from app.security.secrets import decrypt_credentials, encrypt_credentials
from app.tenancy.provider_contracts import (
    CREDENTIAL_FIELDS, GOVERNANCE_FIELDS, SETTING_FIELDS, credentials_supplied, valid_credential, validate_settings,
)


class ProviderNotConfiguredError(
    RuntimeError
):
    pass


def get_provider_config(
    db: Session,
    *,
    tenant_id: str,
    provider: str,
) -> TenantProviderConfig | None:
    return db.get(
        TenantProviderConfig,
        (
            tenant_id,
            provider.strip().lower(),
        ),
    )


def get_provider_credentials(
    db: Session,
    *,
    tenant_id: str,
    provider: str,
) -> dict[str, str]:
    config = get_provider_config(
        db,
        tenant_id=tenant_id,
        provider=provider,
    )

    if (
        config is None
        or not config.enabled
        or not config.encrypted_credentials
    ):
        raise ProviderNotConfiguredError(
            f"Provider is not configured "
            f"for this tenant: {provider}"
        )

    return decrypt_credentials(
        config.encrypted_credentials
    )


logger = logging.getLogger(__name__)


def _saved_credentials(row):
    if row is None or not row.encrypted_credentials:
        return {}
    try:
        return decrypt_credentials(row.encrypted_credentials)
    except (InvalidToken, KeyError, ValueError, RuntimeError):
        raise ModelGovernanceError("Saved credentials could not be read; enter replacement credentials") from None


def _replacement_credentials(provider, row, credentials, enabled):
    fields = {field.name for field in CREDENTIAL_FIELDS[provider]}
    if credentials is not None and credentials.keys() - fields:
        raise ModelGovernanceError("Unsupported credential fields")
    changes = {key: value for key, value in (credentials or {}).items() if value != ""}
    if any(not valid_credential(value) for value in changes.values()):
        raise ModelGovernanceError("Enter valid credential values or leave the fields blank")
    if not changes and not enabled:
        return None
    saved = {} if fields <= changes.keys() else _saved_credentials(row)
    effective = {**saved, **changes}
    if not credentials_supplied(provider, effective):
        raise ModelGovernanceError("Required provider credentials must be supplied")
    return effective if changes else None


def _validate_adapter_settings(provider, config, adapters):
    validate_settings(provider, config)
    if any(not adapter.configuration_is_valid(config) for adapter in adapters.values()):
        raise ModelGovernanceError("Provider settings are invalid")


def set_provider_config(
    db: Session,
    *,
    tenant_id: str,
    provider: str,
    enabled: bool | None,
    credentials: dict[str, str] | None = None,
    config: dict | None = None,
    model_policies: dict | None = None,
    administrative: bool = False,
    require_existing: bool = False,
    actor: str = "operator",
) -> TenantProviderConfig:
    provider = provider.strip().lower()
    if administrative:
        adapters = provider_adapters(provider)
        if provider not in CREDENTIAL_FIELDS or not adapters:
            raise ModelGovernanceError("Unsupported provider")

    # Lock the tenant before checking for a row, including the first write.
    db.scalar(select(Tenant.tenant_id).where(Tenant.tenant_id == tenant_id).with_for_update())
    row = db.get(TenantProviderConfig, (tenant_id, provider), populate_existing=True)
    if row is None and require_existing:
        raise ProviderNotConfiguredError("Configure the tenant provider first")
    previous = row.config_json if row is not None else {}
    previous_enabled = row.enabled if row is not None else False
    if enabled is None:
        enabled = previous_enabled if row is not None else administrative
    if administrative and config is not None:
        allowed = GOVERNANCE_FIELDS | {field.name for field in SETTING_FIELDS.get(provider, ())}
        if config.keys() - allowed:
            raise ModelGovernanceError("Unsupported provider configuration fields")
        legacy_default = config.get("default_model")
        if legacy_default not in (None, ""):
            if "image" not in adapters:
                raise ModelGovernanceError("Provider does not support image defaults")
            registered_model(adapters["image"], legacy_default)

    if administrative or model_policies is not None:
        effective = {**(previous if isinstance(previous, dict) else {}), **(config or {})}
        for key in ("enabled_models", "default_models"):
            before = previous.get(key) if isinstance(previous, dict) else None
            updates = (config or {}).get(key)
            if isinstance(before, dict) and isinstance(updates, dict) and updates:
                effective[key] = {**before, **updates}
    else:
        effective = previous if config is None else config
    for media, policy in (model_policies or {}).items():
        if media not in provider_adapters(provider):
            raise ModelGovernanceError("Provider does not support this media type")
        apply_model_policy(effective, media, policy.enabled_models, policy.default_model)

    if config or model_policies or (administrative and enabled):
        validate_provider_model_config(provider, effective)
    if administrative and (enabled or config or credentials):
        _validate_adapter_settings(provider, effective, adapters)

    replacement = _replacement_credentials(provider, row, credentials, enabled) if administrative else credentials
    encrypted = None
    if replacement is not None:
        try:
            encrypted = encrypt_credentials(replacement)
        except (KeyError, ValueError, TypeError):
            raise ModelGovernanceError("Provider credential encryption is unavailable") from None

    had_credentials = bool(row is not None and row.encrypted_credentials)
    events = []
    if row is None:
        row = TenantProviderConfig(tenant_id=tenant_id, provider=provider)
        db.add(row)
        events.append("configured")
    if encrypted is not None:
        row.encrypted_credentials = encrypted
        events.append("credentials_replaced" if had_credentials else "credentials_supplied")
    if previous_enabled != enabled:
        events.append("enabled" if enabled else "disabled")
    previous_config = previous if isinstance(previous, dict) else {}
    if isinstance(effective, dict):
        if previous_config.get("enabled_models", {}) != effective.get("enabled_models", {}):
            events.append("enabled_models_changed")
        if (previous_config.get("default_models", {}) != effective.get("default_models", {})
                or previous_config.get("default_model") != effective.get("default_model")):
            events.append("default_models_changed")

    row.enabled = enabled
    row.config_json = effective
    db.commit()
    for event in events:
        logger.info("tenant_provider.%s tenant_id=%s provider=%s actor=%s", event, tenant_id, provider, actor)
    return row


def provider_configuration_status(provider, row) -> tuple[bool, bool]:
    if row is None:
        return False, False
    try:
        supplied = credentials_supplied(provider, _saved_credentials(row))
    except ModelGovernanceError:
        return False, False
    try:
        validate_provider_model_config(provider, row.config_json)
        _validate_adapter_settings(provider, row.config_json, provider_adapters(provider))
    except ModelGovernanceError:
        return supplied, False
    return supplied, supplied


def provider_config_to_dict(config: TenantProviderConfig) -> dict:
    """Return only known non-secret settings and validated model IDs."""
    source = config.config_json if isinstance(config.config_json, dict) else {}
    safe = {key: source[key] for key in GOVERNANCE_FIELDS if key in source}
    image = provider_adapters(config.provider).get("image")
    if image is None or safe.get("default_model") not in [item.id for item in image.CAPABILITIES.models]:
        safe.pop("default_model", None)
    try:
        validate_provider_model_config(config.provider, safe)
    except ModelGovernanceError:
        safe = {}
    try:
        validate_settings(config.provider, source)
    except ModelGovernanceError:
        pass
    else:
        safe.update({field.name: source[field.name] for field in SETTING_FIELDS.get(config.provider, ())
                     if field.name in source})
        for field in SETTING_FIELDS.get(config.provider, ()):
            if field.choices and isinstance(safe.get(field.name), str):
                safe[field.name] = safe[field.name].removesuffix("/")
    return {
        "provider": config.provider,
        "enabled": config.enabled,
        "has_credentials": bool(config.encrypted_credentials),
        "config": safe,
    }


def list_provider_configs(
    db: Session,
    *,
    tenant_id: str,
) -> list[TenantProviderConfig]:
    statement = (
        select(TenantProviderConfig)
        .where(
            TenantProviderConfig.tenant_id
            == tenant_id
        )
        .order_by(
            TenantProviderConfig.provider
        )
    )

    return list(
        db.scalars(statement).all()
    )
