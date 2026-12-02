from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.auth.dependencies import SESSION_COOKIE_NAME, get_current_user, get_db
from app.auth.nexus_oauth import AUTHORIZE_PATH
from app.db.models import TenantMembership, User
from app.tenancy.governance import consumer_mode, get_tenancy_governance
from app.tenancy.nexus import NexusDenied, NexusUnavailable
from app.tenancy.nexus_access import WorkOrigin, authorize_request
from app.tenancy.context import TenantContext
from app.tenancy.service import get_tenant_by_hostname


def get_tenant_context(
    request: Request,
    db: Session = Depends(get_db),
) -> TenantContext:
    from app.editor import editor_principal
    editor = editor_principal(request, db)
    if editor is not None:
        return editor
    from app.auth.service_access import service_principal
    principal = service_principal(request, db)
    if principal is not None:
        return principal
    hostname = request.url.hostname

    if hostname is None:
        raise HTTPException(
            status_code=400,
            detail="Unable to determine tenant hostname",
        )

    tenant = get_tenant_by_hostname(
        db,
        hostname,
    )

    if tenant is None:
        raise HTTPException(
            status_code=404,
            detail="Tenant not found",
        )

    return TenantContext(
        tenant=tenant,
    )

def get_authenticated_tenant_context(
    request: Request,
    tenant_context: TenantContext = Depends(
        get_tenant_context
    ),
    current_user: User = Depends(
        get_current_user
    ),
    db: Session = Depends(get_db),
) -> TenantContext:
    from app.auth.principal import RequestPrincipal
    if consumer_mode():
        try:
            admission = authorize_request(db, request, request.cookies.get(SESSION_COOKIE_NAME),
                                          tenant_context.tenant.tenant_id, current_user.user_id)
        except NexusDenied:
            raise HTTPException(403, {"code": "NEXUS_ACCESS_DENIED", "authorize_path": AUTHORIZE_PATH}) from None
        except NexusUnavailable:
            raise HTTPException(503, {"code": "NEXUS_UNAVAILABLE"}) from None
        membership = TenantMembership(tenant_id=admission.local_tenant_id, user_id=admission.user_id,
                                      role=admission.role, status="active")
        return RequestPrincipal(tenant=tenant_context.tenant, membership=membership, actor_user=current_user,
                                actor_user_id=admission.user_id, tenant_id=admission.local_tenant_id,
                                work_origin=WorkOrigin(admission.session_id, admission.canonical_tenant_id))
    if isinstance(tenant_context, RequestPrincipal) and tenant_context.caller_type in {"service", "editor"}:
        return tenant_context
    membership = get_tenancy_governance().get_active_membership(
        db,
        tenant_context.tenant.tenant_id,
        current_user.user_id,
    )

    if membership is None:
        raise HTTPException(
            status_code=403,
            detail="User is not a member of this tenant",
        )

    return RequestPrincipal(
        tenant=tenant_context.tenant, membership=membership, actor_user=current_user,
        actor_user_id=current_user.user_id, tenant_id=tenant_context.tenant.tenant_id,
    )

def get_admin_tenant_context(
    context: TenantContext = Depends(
        get_authenticated_tenant_context
    ),
) -> TenantContext:
    if (
        getattr(context, "caller_type", "user") in {"service", "editor"}
        or context.membership is None
        or (context.membership.role != "admin"
            and not (context.work_origin is not None and context.membership.role == "owner"))
    ):
        raise HTTPException(
            status_code=403,
            detail="Tenant admin access required",
        )

    return context



def require_same_origin_write(request: Request) -> None:
    origin = request.headers.get("origin")
    fetch_site = request.headers.get("sec-fetch-site")
    allowed = fetch_site in {None, "same-origin", "none"}
    if origin:
        try:
            parsed = urlsplit(origin)
            # The development HTTPS proxy preserves the tenant Host while
            # forwarding to Uvicorn over HTTP.
            schemes = {request.url.scheme, "https"}
            allowed = allowed and parsed.scheme in schemes and parsed.netloc == request.url.netloc
            allowed = allowed and not (parsed.path or parsed.query or parsed.fragment)
        except ValueError:
            allowed = False
    if not allowed:
        raise HTTPException(403, "Cross-origin tenant settings change denied")


def require_legacy_tenant_governance() -> None:
    if consumer_mode():
        raise HTTPException(403, "Tenant membership is managed by Nexus")
