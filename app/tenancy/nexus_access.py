"""Nexus authorization at request and persisted work boundaries."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.auth.nexus_oauth import OPERATION, configuration
from app.auth.nexus_store import DatabaseEvidenceStore
from app.tenancy.governance import tenancy_mode
from app.tenancy.nexus import NexusDenied, NexusHTTP, NexusTenantAuthority, TenantAdmission


@dataclass(frozen=True)
class WorkOrigin:
    session_id: str
    canonical_tenant_id: str


def authority(db, tenant_id, *, config=None):
    config = config or configuration()
    return NexusTenantAuthority(config.profile, DatabaseEvidenceStore(db, config, tenant_id), NexusHTTP(config.profile))


def authorize_request(db, request, session_token, tenant_id, user_id):
    config = configuration()
    if request.url.netloc != urlsplit(config.profile.origin).netloc:
        raise NexusDenied("Nexus Origin does not match this tenant surface")
    admission = authority(db, tenant_id, config=config).authorize(db, session_token, tenant_id, OPERATION)
    if admission.user_id != user_id or not admission.session_id:
        raise NexusDenied("IG session does not match the request user")
    admission.require_current()
    return admission


def work_origin(row) -> WorkOrigin | None:
    session_id, tenant_id = row.origin_session_id, row.origin_nexus_tenant_id
    if session_id is None and tenant_id is None:
        return None
    if not session_id or not tenant_id:
        raise NexusDenied("Stored work authorization is incomplete")
    return WorkOrigin(session_id, tenant_id)


def authorize_work(sessions, origin, tenant_id, user_id) -> TenantAdmission | None:
    enabled = tenancy_mode() == "enforce"
    if origin is None and not enabled:
        return None
    if origin is None or not enabled:
        raise NexusDenied("Stored work requires Nexus authorization")
    with sessions() as db:
        admission = authority(db, tenant_id).authorize_session(db, origin.session_id, tenant_id, OPERATION)
        if admission.user_id != user_id or admission.canonical_tenant_id != origin.canonical_tenant_id:
            raise NexusDenied("Stored work origin does not match its owner or tenant")
        admission.require_current()
        return admission


_current_work_check = ContextVar("nexus_work_check", default=None)


@contextmanager
def work_authorization_scope(check):
    prior = _current_work_check.set(check)
    try:
        yield
    finally:
        _current_work_check.reset(prior)


def check_work_authorization():
    check = _current_work_check.get()
    if check is not None:
        return check()
    if tenancy_mode() == "enforce":
        raise NexusDenied("Provider execution requires a Nexus work origin")
    return None
