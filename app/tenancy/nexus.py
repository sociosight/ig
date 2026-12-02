"""Fail-closed IG adapter for the Nexus human Consumer v1 choice profile."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Protocol
import json
import re
from time import monotonic
from urllib.parse import urlsplit

import requests
from sqlalchemy.orm import Session

from app.auth.session import get_session_by_token, is_session_active
from app.db.models import UserIdentity, UserSession
from app.tenancy.service import get_canonical_tenant_id


class NexusDenied(RuntimeError):
    pass


class NexusReauthorizationRequired(NexusDenied):
    pass


class NexusInvalidCredential(NexusReauthorizationRequired):
    pass


class NexusUnavailable(RuntimeError):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def canonical_uuid(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", value,
    ))


@dataclass(frozen=True)
class ConsumerProfile:
    issuer: str
    application_id: str
    client_id: str
    environment: str
    origin: str
    operations: frozenset[str]

    def __post_init__(self):
        for value, path in ((self.issuer, "/api/auth"), (self.origin, "")):
            url = urlsplit(value)
            if (url.scheme != "https" or not url.hostname or url.username is not None
                    or url.query or url.fragment or value != f"https://{url.netloc}{path}"):
                raise ValueError("Expected exact HTTPS Consumer profile URLs")
        if (not canonical_uuid(self.application_id) or not self.client_id
                or self.environment not in {"development", "staging", "production"}
                or not self.operations or any(not re.fullmatch(r"[a-z][a-z0-9_.:-]{1,119}", op)
                                              for op in self.operations)):
            raise ValueError("Invalid Nexus Consumer profile")

    @property
    def resource(self):
        return f"https://{urlsplit(self.issuer).netloc}/api/nexus/v1"


@dataclass
class ResourceNonce:
    value: str | None = field(repr=False)
    save: Callable[[str], None] = field(repr=False)

    def update(self, value: str) -> None:
        self.save(value)
        self.value = value


@dataclass(frozen=True)
class SessionEvidence:
    """Supplied only by a trusted server-side store for one verified OIDC session."""

    identity_id: str
    expires_at: datetime
    access_token: str = field(repr=False)
    # A vetted OAuth/DPoP integration supplies a fresh proof for each challenge.
    proof: Callable[[str, str, str | None], str] = field(repr=False)
    grant_id: str | None = None
    resource_nonce: ResourceNonce | None = field(repr=False, default=None)


class SessionEvidenceStore(Protocol):
    def get(self, session_id: str) -> SessionEvidence | None: ...
    def is_current(self, session_id: str, evidence: SessionEvidence) -> bool: ...
    def invalidate(self, session_id: str, evidence: SessionEvidence) -> None: ...


class ConsumerTransport(Protocol):
    def call(self, method: str, path: str, evidence: SessionEvidence, body: dict | None = None) -> dict: ...


class NexusHTTP:
    """Pinned, bounded HTTPS transport. The credential integration owns DPoP signing."""

    def __init__(self, profile: ConsumerProfile):
        self.profile = profile

    def call(self, method, path, evidence, body=None):
        if not ((method == "POST" and path == "/access-decisions") or (
            method == "GET" and re.fullmatch(r"/tenants/[0-9a-f-]{36}/membership", path)
        )):
            raise NexusUnavailable("Unsupported Nexus request")
        url = self.profile.resource + path
        initial_nonce = evidence.resource_nonce.value if evidence.resource_nonce else None
        nonce = initial_nonce
        deadline = monotonic() + 5
        for attempt in range(2):
            try:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise NexusUnavailable("Nexus request expired")
                proof = evidence.proof(method, url, nonce)
                headers = {"Authorization": f"DPoP {evidence.access_token}", "DPoP": proof,
                           "Accept": "application/json"}
                if method == "POST":
                    headers["Origin"] = self.profile.origin
                with requests.request(method, url, headers=headers, json=body,
                                      timeout=(min(2, remaining), min(3, remaining)),
                                      auth=lambda prepared: prepared, allow_redirects=False, stream=True) as response:
                    # IS uses 404 both for disabled routes and invisible memberships.
                    if response.status_code == 401 and attempt == 0:
                        challenge = response.headers.get("DPoP-Nonce")
                        if challenge and re.fullmatch(r"[!-~]{1,512}", challenge):
                            nonce = challenge
                            continue
                    if response.status_code == 401 and 'error="invalid_token"' in response.headers.get("WWW-Authenticate", ""):
                        raise NexusInvalidCredential("Nexus credential expired or was revoked")
                    if response.status_code in {401, 403, 404}:
                        raise NexusDenied("Nexus did not authorize access")
                    if response.status_code != 200:
                        raise NexusUnavailable("Nexus Consumer unavailable")
                    raw = bytearray()
                    for chunk in response.iter_content(4096):
                        raw.extend(chunk)
                        if len(raw) > 16384 or monotonic() >= deadline:
                            raise NexusUnavailable("Nexus response exceeded limits")
                    result = json.loads(raw)
                    if not isinstance(result, dict):
                        raise NexusUnavailable("Invalid Nexus response")
                    if evidence.resource_nonce and nonce and nonce != initial_nonce:
                        evidence.resource_nonce.update(nonce)
                    return result
            except (NexusDenied, NexusUnavailable):
                raise
            except Exception:
                # Signing and transport exceptions may contain credentials or proofs.
                raise NexusUnavailable("Nexus Consumer unavailable") from None
        raise NexusDenied("Nexus did not authorize access")


@dataclass(frozen=True)
class TenantAdmission:
    local_tenant_id: str
    canonical_tenant_id: str
    user_id: str
    role: str
    decision_id: str
    operation: str
    valid_until: datetime
    session_id: str | None = None

    def require_current(self, now: datetime | None = None) -> None:
        if (now or utc_now()) >= self.valid_until:
            raise NexusDenied("Nexus decision expired")


class NexusTenantAuthority:
    def __init__(self, profile: ConsumerProfile, store: SessionEvidenceStore,
                 transport: ConsumerTransport, clock: Callable[[], datetime] = utc_now):
        self.profile = profile
        self.store = store
        self.transport = transport
        self.clock = clock

    def authorize(self, db: Session, session_token: str, local_tenant_id: str,
                  operation: str) -> TenantAdmission:
        """Call again at consequential boundaries using the originating IG session."""
        session = get_session_by_token(db, session_token) if session_token else None
        if session is None:
            raise NexusDenied("IG session is inactive")
        return self.authorize_session(db, session.session_id, local_tenant_id, operation)

    def authorize_session(self, db: Session, session_id: str, local_tenant_id: str,
                          operation: str) -> TenantAdmission:
        """For trusted execution contexts using the stored origin session ID."""
        session = db.get(UserSession, session_id, populate_existing=True)
        if operation not in self.profile.operations or session is None or not is_session_active(session):
            raise NexusDenied("Inactive IG session or unapproved operation")
        try:
            evidence = self.store.get(session.session_id)
        except (NexusDenied, NexusUnavailable):
            raise
        except Exception:
            raise NexusUnavailable("IS session evidence unavailable") from None
        if (evidence is None or evidence.expires_at.tzinfo is None
                or self.clock() >= evidence.expires_at or not evidence.access_token):
            raise NexusReauthorizationRequired("Verified IS Consumer credential required")
        identity = db.get(UserIdentity, evidence.identity_id)
        if identity is None or identity.user_id != session.user_id or identity.issuer != self.profile.issuer:
            raise NexusDenied("Verified IS identity does not match IG session")
        canonical_id = get_canonical_tenant_id(db, local_tenant_id)
        if not canonical_uuid(canonical_id):
            raise NexusDenied("Canonical tenant mapping required")

        actor = {"kind": "human", "issuer": identity.issuer, "subject": identity.subject}
        membership = self._call(session_id, "GET", f"/tenants/{canonical_id}/membership", evidence)
        member = membership.get("membership")
        if (membership.get("tenantId") != canonical_id or membership.get("actor") != actor
                or not isinstance(member, dict) or member.get("role") not in ("owner", "admin", "member")
                or member.get("status") != "active" or type(member.get("version")) is not int
                or member["version"] < 1):
            raise NexusDenied("Effective Nexus membership required")

        target = {"applicationId": self.profile.application_id, "operation": operation}
        decision = self._call(session_id, "POST", "/access-decisions", evidence, {"tenantId": canonical_id, **target})
        caller = {"clientId": self.profile.client_id, "applicationId": self.profile.application_id,
                  "environment": self.profile.environment}
        if (decision.get("allowed") is not True or decision.get("code") != "access_allowed"
                or decision.get("actor") != actor or decision.get("caller") != caller
                or decision.get("tenantId") != canonical_id or decision.get("target") != target
                or type(decision.get("membershipVersion")) is not int
                or decision["membershipVersion"] != member["version"]
                or not canonical_uuid(decision.get("decisionId"))):
            raise NexusDenied("Nexus decision denied or does not match")
        try:
            evaluated = _timestamp(decision["evaluatedAt"])
            valid_until = _timestamp(decision["validUntil"])
            deadline = min(valid_until, evidence.expires_at,
                           session.expires_at.replace(tzinfo=timezone.utc))
        except (KeyError, ValueError, TypeError):
            raise NexusDenied("Invalid Nexus decision deadline") from None
        now = self.clock()
        if not evaluated <= now < deadline or valid_until > evaluated + timedelta(seconds=5):
            raise NexusDenied("Nexus decision expired or outside validity window")
        # Re-read the local fences after I/O so a changed mapping/session cannot
        # adopt an allow issued for the prior context.
        current_session = db.get(type(session), session.session_id, populate_existing=True)
        current_identity = db.get(UserIdentity, evidence.identity_id, populate_existing=True)
        if (get_canonical_tenant_id(db, local_tenant_id) != canonical_id
                or current_identity is None or current_identity.issuer != actor["issuer"]
                or current_identity.subject != actor["subject"] or current_session is None
                or current_session.user_id != current_identity.user_id
                or not is_session_active(current_session) or self.clock() >= deadline
                or (evidence.grant_id is not None and not self.store.is_current(session_id, evidence))):
            raise NexusDenied("Local tenant mapping or session changed")
        return TenantAdmission(local_tenant_id, canonical_id, session.user_id, member["role"],
                               decision["decisionId"], operation, deadline, session_id)

    def _call(self, session_id, method, path, evidence, body=None):
        try:
            return self.transport.call(method, path, evidence, body)
        except NexusInvalidCredential:
            if evidence.grant_id is not None:
                self.store.invalidate(session_id, evidence)
            raise


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Timezone required")
    return parsed
