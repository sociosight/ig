from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from getpass import getpass

from sqlalchemy import select

# Prefer the checked-out application when invoked as python scripts/....
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.media.model_governance import ModelGovernanceError
from app.ops.database_safety import (
    UnsafeDatabaseTarget, add_write_confirmation_arguments, require_safe_admin_target,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Configure a model/media provider for an IG tenant."
        )
    )

    tenant_group = (
        parser.add_mutually_exclusive_group(
            required=False
        )
    )

    tenant_group.add_argument(
        "--tenant-id",
        help="Tenant UUID",
    )

    tenant_group.add_argument(
        "--tenant-slug",
        help="Tenant slug",
    )

    parser.add_argument(
        "--provider",
        required=True,
        help=(
            "Provider name, for example 'openai'"
        ),
    )

    parser.add_argument(
        "--disable",
        action="store_true",
        help=(
            "Store the provider configuration as disabled."
        ),
    )

    add_write_confirmation_arguments(parser)
    return parser.parse_args()


def resolve_tenant(
    db,
    *,
    tenant_id: str | None,
    tenant_slug: str | None,
) -> Tenant:
    from app.db.models import Tenant

    if tenant_id is not None:
        tenant = db.get(
            Tenant,
            tenant_id,
        )

        if tenant is None:
            raise RuntimeError(
                f"Tenant not found: "
                f"{tenant_id}"
            )

        return tenant

    if tenant_slug is not None:
        tenant = db.scalar(
            select(Tenant).where(
                Tenant.slug
                == tenant_slug
            )
        )

        if tenant is None:
            raise RuntimeError(
                f"Tenant not found: "
                f"{tenant_slug}"
            )

        return tenant

    tenants = list(
        db.scalars(
            select(Tenant)
            .order_by(
                Tenant.created_at.asc()
            )
        ).all()
    )

    if not tenants:
        raise RuntimeError(
            "No tenants exist"
        )

    if len(tenants) > 1:
        raise RuntimeError(
            "Multiple tenants exist. Specify --tenant-id or --tenant-slug."
        )

    return tenants[0]


def read_json_object(
    *,
    prompt: str,
    secret: bool = False,
    allow_empty: bool = True,
) -> dict | None:
    reader = (
        getpass
        if secret
        else input
    )

    raw_value = reader(
        prompt
    ).strip()

    if not raw_value:
        if allow_empty:
            return None

        raise RuntimeError(
            "Value is required"
        )

    try:
        value = json.loads(
            raw_value
        )
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            "Invalid JSON"
        ) from exc

    if not isinstance(
        value,
        dict,
    ):
        raise RuntimeError(
            "Expected a JSON object"
        )

    return value


def normalize_credentials(
    credentials: dict | None,
) -> dict[str, str] | None:
    if credentials is None:
        return None

    result: dict[str, str] = {}

    for key, value in (
        credentials.items()
    ):
        if not isinstance(
            value,
            (
                str,
                int,
                float,
                bool,
            ),
        ):
            raise RuntimeError(
                "Credential values must be scalar values"
            )

        result[
            str(key)
        ] = str(value)

    return result


def main() -> None:
    args = parse_args()
    require_safe_admin_target(
        os.environ.get("DATABASE_URL"),
        allow_production_write=args.allow_production_write,
        confirm_database_target=args.confirm_database_target,
    )
    # Refuse unsafe targets before importing the engine, connecting, or prompting.
    from app.db.database import SessionLocal
    from app.media.model_governance import model_policy, provider_adapters
    from app.tenancy.provider_configs import provider_config_to_dict, set_provider_config
    from app.tenancy.provider_contracts import CREDENTIAL_FIELDS, SETTING_FIELDS

    provider = (
        args.provider
        .strip()
        .lower()
    )

    if not provider:
        raise RuntimeError(
            "Provider is required"
        )

    print()
    print(
        "Enter provider credentials as JSON."
    )
    print(
        "Example:"
    )
    if provider not in CREDENTIAL_FIELDS:
        raise ModelGovernanceError("Unsupported provider")
    print(json.dumps({field.name: "..." for field in CREDENTIAL_FIELDS[provider]}))
    print(
        "Leave blank to preserve existing credentials."
    )

    credentials = (
        normalize_credentials(
            read_json_object(
                prompt=(
                    "Credentials JSON: "
                ),
                secret=True,
                allow_empty=True,
            )
        )
    )

    print()
    print(
        "Enter non-secret provider configuration as JSON."
    )
    print(
        "Example:"
    )
    catalogs = provider_adapters(provider)
    policies = {media: model_policy(adapter, {}, media) for media, adapter in catalogs.items()}
    example = {
        "default_models": {media: policy.default for media, policy in policies.items() if policy.default},
        "enabled_models": {media: list(policy.enabled) for media, policy in policies.items()},
    }
    example.update({
        field.name: field.choices[0] if field.choices else field.example
        for field in SETTING_FIELDS.get(provider, ())
    })
    print(json.dumps(example))
    print(
        "Omitted settings preserve existing configuration."
    )

    config = read_json_object(
        prompt="Config JSON: ",
        secret=False,
        allow_empty=True,
    )

    db = SessionLocal()

    try:
        tenant = resolve_tenant(
            db,
            tenant_id=args.tenant_id,
            tenant_slug=args.tenant_slug,
        )

        provider_config = (
            set_provider_config(
                db,
                tenant_id=(
                    tenant.tenant_id
                ),
                provider=provider,
                enabled=(
                    not args.disable
                ),
                credentials=credentials,
                config=config,
                administrative=True,
            )
        )

        result = (
            provider_config_to_dict(
                provider_config
            )
        )

        print()
        print(
            "Provider configured."
        )
        print(
            f"Tenant: "
            f"{tenant.name} "
            f"({tenant.slug})"
        )
        print(
            f"Provider: "
            f"{result['provider']}"
        )
        print(
            f"Enabled: "
            f"{result['enabled']}"
        )
        print(
            f"Has credentials: "
            f"{result['has_credentials']}"
        )
        for media, adapter in catalogs.items():
            policy = model_policy(adapter, result["config"], media)
            print(f"{media} default: {policy.default or 'none'}")
            print(f"{media} enabled models: {', '.join(policy.enabled) or 'none'}")
        # Do not print arbitrary configuration: secrets may have been misplaced there.


    finally:
        db.close()


if __name__ == "__main__":
    try:
        main()
    except (UnsafeDatabaseTarget, ModelGovernanceError) as exc:
        raise SystemExit(str(exc)) from None