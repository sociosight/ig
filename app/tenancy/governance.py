"""Choose tenant authority without changing IG's local ownership checks."""

import logging
import os
from typing import TYPE_CHECKING, Literal, Protocol

from sqlalchemy.orm import Session

from app.db.models import TenantMembership
from app.tenancy.membership import get_tenant_membership
from app.tenancy.nexus import NexusDenied

if TYPE_CHECKING:
    from app.tenancy.nexus import TenantAdmission


TenancyMode = Literal["legacy", "shadow", "enforce"]
logger = logging.getLogger(__name__)


class TenancyGovernance(Protocol):
    def get_active_membership(self, db: Session, tenant_id: str, user_id: str) -> TenantMembership | None: ...

    def browser_membership(
        self, db: Session, request, session_token: str | None, tenant_id: str, user_id: str,
    ) -> tuple[TenantMembership | None, "TenantAdmission | None"]: ...


class LegacyTenancyGovernance:
    def get_active_membership(self, db: Session, tenant_id: str, user_id: str) -> TenantMembership | None:
        return get_tenant_membership(db, tenant_id, user_id)

    def browser_membership(self, db, request, session_token, tenant_id, user_id):
        return self.get_active_membership(db, tenant_id, user_id), None


class ShadowTenancyGovernance(LegacyTenancyGovernance):
    def browser_membership(self, db, request, session_token, tenant_id, user_id):
        from app.tenancy.nexus_access import authorize_request

        legacy = self.get_active_membership(db, tenant_id, user_id)
        legacy_role = legacy.role if legacy else None
        nexus_role = None
        try:
            # Keep observation, nonce writes and credential invalidation out of the
            # caller's legacy transaction. Never persist the compared decision.
            with Session(bind=db.get_bind()) as observer:
                admission = authorize_request(observer, request, session_token, tenant_id, user_id)
                nexus_role = admission.role
                outcome = "allow"
        except NexusDenied:
            outcome = "deny"
        except Exception:
            # Shadow must preserve a legacy allow or denial even if its dependencies fail.
            outcome = "unavailable"
        logger.info("nexus.shadow legacy=%s nexus=%s role_match=%s",
                    "allow" if legacy is not None else "deny", outcome,
                    legacy_role == nexus_role if legacy is not None and outcome == "allow" else None)
        return legacy, None


class EnforcedTenancyGovernance:
    def get_active_membership(self, db, tenant_id, user_id):
        raise NexusDenied("A bound human Consumer session is required")

    def browser_membership(self, db, request, session_token, tenant_id, user_id):
        from app.tenancy.nexus_access import authorize_request

        admission = authorize_request(db, request, session_token, tenant_id, user_id)
        membership = TenantMembership(tenant_id=admission.local_tenant_id, user_id=admission.user_id,
                                      role="admin" if admission.role == "owner" else admission.role, status="active")
        return membership, admission


def tenancy_mode() -> TenancyMode:
    mode = os.environ.get("NEXUS_TENANCY_MODE", "legacy")
    if mode not in ("legacy", "shadow", "enforce"):
        raise RuntimeError("NEXUS_TENANCY_MODE must be legacy, shadow or enforce")
    return mode


def get_tenancy_governance() -> TenancyGovernance:
    return {
        "legacy": LegacyTenancyGovernance,
        "shadow": ShadowTenancyGovernance,
        "enforce": EnforcedTenancyGovernance,
    }[tenancy_mode()]()
