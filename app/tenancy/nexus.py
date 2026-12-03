"""Fail-closed IG adapter for the Nexus human Consumer v1 choice profile."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Protocol
import json
import re
from time import monotonic
from urllib.parse import urlsplit

import requests
from sqlalchemy.orm import Session

from app.auth.session import get_session_by_token, is_session_active
from app.db.models import UserIdentity, UserSession
from app.tenancy.nexus_diagnostics import event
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
            event("upstream_request", "unsupported_endpoint", outcome="reject")
            raise NexusUnavailable("Unsupported Nexus request")
        endpoint = "access_decision" if method == "POST" else "membership"
        stage = f"{endpoint}_http"
        url = self.profile.resource + path
        initial_nonce = evidence.resource_nonce.value if evidence.resource_nonce else None
        nonce = initial_nonce
        deadline = monotonic() + 5
        for attempt in (1, 2):
            started = monotonic()
            phase = "dpop_signing"
            http_fields = {"attempt": attempt}
            try:
                remaining = deadline - started
                if remaining <= 0:
                    event(stage, "upstream_budget_exhausted", outcome="reject", attempt=attempt)
                    raise NexusUnavailable("Nexus request expired")
                proof = evidence.proof(method, url, nonce)
                headers = {"Authorization": f"DPoP {evidence.access_token}", "DPoP": proof,
                           "Accept": "application/json"}
                if method == "POST":
                    headers["Origin"] = self.profile.origin
                phase = "transport"
                event(stage, "upstream_request_started", outcome="start", attempt=attempt, nonce_used=bool(nonce))
                with requests.request(method, url, headers=headers, json=body,
                                      timeout=(min(2, remaining), min(3, remaining)),
                                      auth=lambda prepared: prepared, allow_redirects=False, stream=True) as response:
                    status = response.status_code
                    challenge = response.headers.get("DPoP-Nonce")
                    http_fields.update(http_status=status, nonce_header_present=bool(challenge),
                                       headers_ms=round((monotonic() - started) * 1000, 1),
                                       upstream_date_offset_ms=_http_date_offset_ms(response.headers.get("Date")))
                    event(stage, "upstream_http_status", outcome="received", **http_fields)
                    # IS uses 404 both for disabled routes and invisible memberships.
                    if status == 401:
                        valid_challenge = bool(challenge and re.fullmatch(r"[!-~]{1,512}", challenge))
                        if attempt == 1 and valid_challenge:
                            event(stage, "dpop_nonce_retry", outcome="retry", **http_fields)
                            nonce = challenge
                            continue
                        authenticate = response.headers.get("WWW-Authenticate", "")
                        if 'error="invalid_token"' in authenticate:
                            event(stage, "upstream_invalid_token", outcome="reject", **http_fields)
                            raise NexusInvalidCredential("Nexus credential expired or was revoked")
                        if valid_challenge:
                            reason = "dpop_nonce_retry_exhausted"
                        elif challenge or 'error="use_dpop_nonce"' in authenticate:
                            reason = "dpop_nonce_challenge_invalid"
                        elif 'error="invalid_dpop_proof"' in authenticate:
                            reason = "dpop_proof_rejected"
                        else:
                            reason = "upstream_http_denied"
                        event(stage, reason, outcome="reject", **http_fields)
                    elif status in {403, 404}:
                        event(stage, "upstream_http_denied", outcome="reject", **http_fields)
                    if status in {401, 403, 404}:
                        raise NexusDenied("Nexus did not authorize access")
                    if status != 200:
                        event(stage, "upstream_http_unavailable", outcome="reject", **http_fields)
                        raise NexusUnavailable("Nexus Consumer unavailable")
                    phase = "response_read"
                    raw = bytearray()
                    for chunk in response.iter_content(4096):
                        raw.extend(chunk)
                        too_large = len(raw) > 16384
                        if too_large or monotonic() >= deadline:
                            reason = "upstream_body_too_large" if too_large else "upstream_budget_exhausted"
                            event(stage, reason, outcome="reject", **http_fields)
                            raise NexusUnavailable("Nexus response exceeded limits")
                    phase = "response_decode"
                    result = json.loads(raw)
                    if not isinstance(result, dict):
                        event(stage, "upstream_response_not_object", outcome="reject", **http_fields)
                        raise NexusUnavailable("Invalid Nexus response")
                    phase = "nonce_persistence"
                    if evidence.resource_nonce and nonce and nonce != initial_nonce:
                        evidence.resource_nonce.update(nonce)
                    event(stage, "upstream_response_received", duration_ms=round((monotonic() - started) * 1000, 1),
                          **http_fields)
                    return result
            except (NexusDenied, NexusUnavailable):
                raise
            except requests.Timeout:
                event(stage, "upstream_timeout", outcome="reject", phase=phase, **http_fields)
                raise NexusUnavailable("Nexus Consumer unavailable") from None
            except Exception:
                # Signing and transport exceptions may contain credentials or proofs.
                event(stage, "upstream_call_failed", outcome="reject", phase=phase, **http_fields)
                raise NexusUnavailable("Nexus Consumer unavailable") from None
        event(stage, "dpop_nonce_retry_exhausted", outcome="reject")
        raise NexusDenied("Nexus did not authorize access")


def _http_date_offset_ms(value):
    if isinstance(value, str) and len(value) <= 64:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is not None:
                return round((date - utc_now()).total_seconds() * 1000, 1)
        except (ValueError, OverflowError):
            pass
    return None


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
        now = now or utc_now()
        if now >= self.valid_until:
            event("request_fence", "admission_expired", outcome="reject",
                  remaining_ms=_milliseconds(self.valid_until - now))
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
            reason = "session_not_found" if session_token else "session_cookie_missing"
            event("local_session", reason, outcome="reject")
            raise NexusDenied("IG session is inactive")
        return self.authorize_session(db, session.session_id, local_tenant_id, operation)

    def authorize_session(self, db: Session, session_id: str, local_tenant_id: str,
                          operation: str) -> TenantAdmission:
        """For trusted execution contexts using the stored origin session ID."""
        session = db.get(UserSession, session_id, populate_existing=True)
        if operation not in self.profile.operations:
            event("local_session", "operation_not_configured", outcome="reject")
            raise NexusDenied("Inactive IG session or unapproved operation")
        if session is None or not is_session_active(session):
            if session is None:
                reason = "session_not_found"
            else:
                reason = "session_revoked" if session.revoked_at is not None else "session_expired"
            event("local_session", reason, outcome="reject")
            raise NexusDenied("Inactive IG session or unapproved operation")
        event("local_session", "session_active")
        try:
            evidence = self.store.get(session.session_id)
        except (NexusDenied, NexusUnavailable):
            raise
        except Exception:
            event("consumer_grant", "grant_evidence_unavailable", outcome="reject")
            raise NexusUnavailable("IS session evidence unavailable") from None
        if evidence is None:
            reason = "grant_evidence_missing"
        elif evidence.expires_at.tzinfo is None:
            reason = "grant_deadline_invalid"
        elif self.clock() >= evidence.expires_at:
            reason = "grant_expired_before_request"
        elif not evidence.access_token:
            reason = "grant_token_missing"
        else:
            reason = None
        if reason:
            event("consumer_grant", reason, outcome="reject")
            raise NexusReauthorizationRequired("Verified IS Consumer credential required")
        identity = db.get(UserIdentity, evidence.identity_id)
        if identity is None:
            reason = "grant_identity_missing"
        elif identity.user_id != session.user_id:
            reason = "grant_identity_user_mismatch"
        elif identity.issuer != self.profile.issuer:
            reason = "grant_identity_issuer_mismatch"
        else:
            reason = None
        if reason:
            event("local_identity", reason, outcome="reject")
            raise NexusDenied("Verified IS identity does not match IG session")
        event("local_identity", "grant_identity_matches_session")
        canonical_id = get_canonical_tenant_id(db, local_tenant_id)
        if not canonical_uuid(canonical_id):
            reason = "canonical_mapping_missing" if canonical_id is None else "canonical_mapping_invalid"
            event("tenant_mapping", reason, outcome="reject")
            raise NexusDenied("Canonical tenant mapping required")
        event("tenant_mapping", "canonical_mapping_valid")

        actor = {"kind": "human", "issuer": identity.issuer, "subject": identity.subject}
        membership = self._call(session_id, "GET", f"/tenants/{canonical_id}/membership", evidence)
        member = membership.get("membership")
        reason = _membership_rejection(membership, member, canonical_id, actor)
        if reason:
            event("membership_contract", reason, outcome="reject")
            raise NexusDenied("Effective Nexus membership required")
        event("membership_contract", "membership_valid")

        target = {"applicationId": self.profile.application_id, "operation": operation}
        decision = self._call(session_id, "POST", "/access-decisions", evidence, {"tenantId": canonical_id, **target})
        caller = {"clientId": self.profile.client_id, "applicationId": self.profile.application_id,
                  "environment": self.profile.environment}
        decision_code = decision.get("code")
        if decision.get("allowed") is not True or decision_code != "access_allowed":
            reason = "decision_denied" if decision.get("allowed") is False else "decision_outcome_invalid"
            code = decision_code if decision_code in ("access_allowed", "access_denied") else "other_or_missing"
            event("decision_outcome", reason, outcome="reject", upstream_code=code)
            raise NexusDenied("Nexus decision denied or does not match")
        event("decision_outcome", "decision_allowed", upstream_code="access_allowed")
        reason = _decision_binding_rejection(decision, actor, caller, canonical_id, target)
        observed_caller = decision.get("caller")
        observed_environment = observed_caller.get("environment") if isinstance(observed_caller, dict) else None
        environment = (
            observed_environment if observed_environment in ("development", "staging", "production")
            else "other_or_missing"
        )
        if reason:
            event("decision_binding", reason, outcome="reject", caller_environment=environment)
            raise NexusDenied("Nexus decision denied or does not match")
        event("decision_binding", "decision_binding_matches", caller_environment=environment)
        if type(decision.get("membershipVersion")) is not int:
            reason = "decision_membership_version_invalid"
        elif decision["membershipVersion"] != member["version"]:
            reason = "decision_membership_version_mismatch"
        else:
            reason = None
        if reason:
            event("membership_version", reason, outcome="reject")
            raise NexusDenied("Nexus decision denied or does not match")
        event("membership_version", "membership_version_matches")
        if not canonical_uuid(decision.get("decisionId")):
            event("decision_contract", "decision_id_invalid", outcome="reject")
            raise NexusDenied("Nexus decision denied or does not match")
        try:
            evaluated = _timestamp(decision["evaluatedAt"])
            valid_until = _timestamp(decision["validUntil"])
            deadlines = {"decision": valid_until, "grant": evidence.expires_at,
                         "session": session.expires_at.replace(tzinfo=timezone.utc)}
            deadline_source = min(deadlines, key=deadlines.__getitem__)
            deadline = deadlines[deadline_source]
        except (KeyError, ValueError, TypeError):
            event("decision_time", "decision_timestamp_invalid", outcome="reject")
            raise NexusDenied("Invalid Nexus decision deadline") from None
        now = self.clock()
        timing = {"decision_age_ms": _milliseconds(now - evaluated),
                  "remaining_ms": _milliseconds(deadline - now),
                  "validity_window_ms": _milliseconds(valid_until - evaluated),
                  "deadline_source": deadline_source}
        if evaluated > now:
            reason = "decision_evaluated_in_future"
        elif now >= deadline:
            reason = "decision_deadline_expired"
        elif valid_until > evaluated + timedelta(seconds=5):
            reason = "decision_window_exceeds_five_seconds"
        else:
            reason = None
        if reason:
            event("decision_time", reason, outcome="reject", **timing)
            raise NexusDenied("Nexus decision expired or outside validity window")
        event("decision_time", "decision_time_valid", **timing)
        # Re-read the local fences after I/O so a changed mapping/session cannot
        # adopt an allow issued for the prior context.
        current_session = db.get(type(session), session.session_id, populate_existing=True)
        current_identity = db.get(UserIdentity, evidence.identity_id, populate_existing=True)
        if get_canonical_tenant_id(db, local_tenant_id) != canonical_id:
            fence, reason = "tenant_fence", "tenant_mapping_changed"
        elif (current_identity is None or current_identity.issuer != actor["issuer"]
              or current_identity.subject != actor["subject"]):
            fence, reason = "identity_fence", "identity_changed"
        elif current_session is None or current_session.user_id != current_identity.user_id:
            fence, reason = "session_fence", "session_owner_changed_or_missing"
        elif not is_session_active(current_session):
            fence, reason = "session_fence", "session_inactive_during_check"
        else:
            fenced_at = self.clock()
            if fenced_at >= deadline:
                event("decision_fence", "deadline_expired_during_fence", outcome="reject",
                      deadline_source=deadline_source, remaining_ms=_milliseconds(deadline - fenced_at))
                raise NexusDenied("Local tenant mapping or session changed")
            fence = reason = None
        if reason:
            event(fence, reason, outcome="reject")
            raise NexusDenied("Local tenant mapping or session changed")
        event("local_fence", "tenant_identity_session_current", remaining_ms=_milliseconds(deadline - fenced_at))
        if evidence.grant_id is not None and not self.store.is_current(session_id, evidence):
            event("grant_fence", "grant_not_current", outcome="reject")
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


def _membership_rejection(membership, member, canonical_id, actor):
    if membership.get("tenantId") != canonical_id:
        return "membership_tenant_mismatch"
    if membership.get("actor") != actor:
        return "membership_actor_mismatch"
    if not isinstance(member, dict):
        return "membership_missing_or_invalid"
    if member.get("role") not in ("owner", "admin", "member"):
        return "membership_role_invalid"
    if member.get("status") != "active":
        return "membership_not_active"
    if type(member.get("version")) is not int or member["version"] < 1:
        return "membership_version_invalid"
    return None


def _decision_binding_rejection(decision, actor, caller, canonical_id, target):
    if decision.get("actor") != actor:
        return "decision_actor_mismatch"
    actual_caller = decision.get("caller")
    if not isinstance(actual_caller, dict):
        return "decision_caller_invalid"
    if actual_caller.get("clientId") != caller["clientId"]:
        return "decision_caller_client_mismatch"
    if actual_caller.get("applicationId") != caller["applicationId"]:
        return "decision_caller_application_mismatch"
    if actual_caller.get("environment") != caller["environment"]:
        return "decision_caller_environment_mismatch"
    if actual_caller != caller:
        return "decision_caller_contract_mismatch"
    if decision.get("tenantId") != canonical_id:
        return "decision_tenant_mismatch"
    actual_target = decision.get("target")
    if not isinstance(actual_target, dict):
        return "decision_target_invalid"
    if actual_target.get("applicationId") != target["applicationId"]:
        return "decision_target_application_mismatch"
    if actual_target.get("operation") != target["operation"]:
        return "decision_operation_mismatch"
    if actual_target != target:
        return "decision_target_contract_mismatch"
    return None


def _milliseconds(delta):
    return round(delta.total_seconds() * 1000, 3)


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Timezone required")
    return parsed
