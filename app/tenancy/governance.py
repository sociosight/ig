"""Select tenancy mode and isolate legacy membership lookup."""
import os
from typing import Protocol

from sqlalchemy.orm import Session

from app.db.models import TenantMembership
from app.tenancy.membership import get_tenant_membership


class TenancyGovernance(Protocol):
    def get_active_membership(
        self, db: Session, tenant_id: str, user_id: str,
    ) -> TenantMembership | None: ...


class LegacyTenancyGovernance:
    def get_active_membership(
        self, db: Session, tenant_id: str, user_id: str,
    ) -> TenantMembership | None:
        return get_tenant_membership(db, tenant_id, user_id)


def consumer_mode() -> bool:
    mode = os.environ.get("NEXUS_TENANCY_MODE", "legacy")
    if mode not in {"legacy", "consumer"}:
        raise RuntimeError("NEXUS_TENANCY_MODE must be legacy or consumer")
    return mode == "consumer"


def get_tenancy_governance() -> TenancyGovernance:
    if consumer_mode():
        raise RuntimeError("Legacy membership lookup requires legacy tenancy mode")
    return LegacyTenancyGovernance()
