from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.db.models import Tenant, TenantMembership

if TYPE_CHECKING:
    from app.tenancy.nexus_access import WorkOrigin


@dataclass(frozen=True)
class TenantContext:
    tenant: Tenant
    membership: TenantMembership | None = None
    work_origin: WorkOrigin | None = None
