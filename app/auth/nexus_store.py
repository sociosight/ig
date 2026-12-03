"""Encrypted, session-bound OAuth state shared across IG server instances."""

from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
import hmac
import json
import re
from secrets import token_urlsafe
from uuid import uuid4

from cryptography.fernet import InvalidToken
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import delete, select, update

from app.auth.is_oidc import create_pkce_verifier
from app.auth.nexus_crypto import dpop_proof, hash_b64, load_p256_pem
from app.auth.nexus_oauth import NexusConfiguration, authorization_url, custody_cipher
from app.auth.session import is_session_active
from app.core.time import as_utc, utc_now
from app.db.models import IsOidcFlow, NexusConsumerFlow, NexusConsumerGrant, Tenant, UserIdentity, UserSession
from app.tenancy.nexus import NexusDenied, NexusUnavailable, ResourceNonce, SessionEvidence
from app.tenancy.nexus_diagnostics import correlate_grant, event

FLOW_TTL = timedelta(minutes=10)


def _session_context(db, session_id, tenant_id, config, *, lock=False):
    statement = select(UserSession).where(UserSession.session_id == session_id)
    session = db.scalar((statement.with_for_update() if lock else statement).execution_options(populate_existing=True))
    identity = db.get(UserIdentity, session.oidc_identity_id, populate_existing=True) if session and session.oidc_identity_id else None
    tenant = db.get(Tenant, tenant_id, populate_existing=True)
    if not session or not is_session_active(session):
        stage, reason = "grant_session_binding", "grant_session_inactive"
    elif not identity:
        stage, reason = "local_identity", "oidc_identity_missing"
    elif identity.user_id != session.user_id:
        stage, reason = "local_identity", "oidc_identity_user_mismatch"
    elif identity.issuer != config.profile.issuer:
        stage, reason = "local_identity", "oidc_identity_issuer_mismatch"
    elif not tenant or tenant.status != "active":
        stage, reason = "tenant_mapping", "local_tenant_inactive"
    elif tenant.nexus_tenant_id != config.tenant_id:
        stage = "tenant_mapping"
        reason = "canonical_mapping_missing" if tenant.nexus_tenant_id is None else "canonical_mapping_profile_mismatch"
    else:
        stage = reason = None
    if reason:
        event(stage, reason, outcome="reject")
        raise NexusDenied("A current IG OIDC session and mapped Nexus tenant are required")
    event("local_identity", "oidc_identity_bound")
    event("tenant_mapping", "canonical_mapping_matches_profile")
    binding = [config.binding, session.session_id, session.user_id, identity.identity_id,
               identity.issuer, identity.subject, tenant.tenant_id, tenant.nexus_tenant_id]
    return session, identity, binding


def _encrypt(binding, purpose, record_id, **data):
    envelope = {"binding": binding, "purpose": purpose, "record_id": record_id, **data}
    return custody_cipher().encrypt(json.dumps(envelope, separators=(",", ":")).encode()).decode("ascii")


def _decrypt(ciphertext, binding, purpose, record_id):
    try:
        envelope = json.loads(custody_cipher().decrypt(ciphertext.encode("ascii")))
    except (InvalidToken, ValueError, UnicodeError, RecursionError):
        raise NexusUnavailable("Nexus credential custody unavailable") from None
    if (not isinstance(envelope, dict) or envelope.get("binding") != binding
            or envelope.get("purpose") != purpose or envelope.get("record_id") != record_id):
        raise NexusDenied("Nexus credential is bound to another session or tenant")
    return envelope


def _private_pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode("ascii")


def start_flow(db, session_id, tenant_id, config: NexusConfiguration):
    session, _, binding = _session_context(db, session_id, tenant_id, config, lock=True)
    state, nonce = token_urlsafe(32), token_urlsafe(32)
    verifier = create_pkce_verifier()
    key = ec.generate_private_key(ec.SECP256R1())
    flow_id = str(uuid4())
    row = db.get(NexusConsumerFlow, session_id, populate_existing=True)
    if row is None:
        row = NexusConsumerFlow(session_id=session_id)
        db.add(row)
    row.flow_id = flow_id
    row.state_hash, row.nonce_hash = hash_b64(state), hash_b64(nonce)
    row.expires_at = min(utc_now() + FLOW_TTL, as_utc(session.expires_at))
    row.ciphertext = _encrypt(binding, "flow", flow_id, verifier=verifier, key=_private_pem(key))
    url = authorization_url(config, state=state, verifier=verifier, sender_key=key)
    db.commit()
    return url, nonce


@dataclass(frozen=True)
class ClaimedFlow:
    flow_id: str
    subject: str = field(repr=False)
    binding: list[str] = field(repr=False)
    verifier: str = field(repr=False)
    key: ec.EllipticCurvePrivateKey = field(repr=False)


def claim_flow(db, session_id, tenant_id, config, state, nonce):
    if any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", value)
           for value in (state, nonce)):
        raise NexusDenied("Invalid Nexus authorization state")
    _, identity, binding = _session_context(db, session_id, tenant_id, config, lock=True)
    row = db.get(NexusConsumerFlow, session_id, populate_existing=True)
    if (not row or not row.ciphertext or row.expires_at <= utc_now()
            or not hmac.compare_digest(row.state_hash, hash_b64(state))
            or not hmac.compare_digest(row.nonce_hash, hash_b64(nonce))):
        raise NexusDenied("Invalid or expired Nexus authorization state")
    envelope = _decrypt(row.ciphertext, binding, "flow", row.flow_id)
    flow = ClaimedFlow(row.flow_id, identity.subject, binding, envelope["verifier"], load_p256_pem(envelope["key"]))
    # Session row lock serializes claims, restarts and logout. Release it before network I/O.
    row.ciphertext = None
    db.commit()
    return flow


def finish_flow(db, session_id, tenant_id, config, flow, token, expiry):
    session, _, binding = _session_context(db, session_id, tenant_id, config, lock=True)
    row = db.get(NexusConsumerFlow, session_id, populate_existing=True)
    expires_at = min(expiry, as_utc(session.expires_at))
    if (not row or row.flow_id != flow.flow_id or row.ciphertext is not None or row.expires_at <= utc_now()
            or expires_at <= utc_now() or binding != flow.binding):
        raise NexusDenied("Nexus authorization is no longer current")
    grant = db.get(NexusConsumerGrant, session_id, populate_existing=True)
    if grant is None:
        grant = NexusConsumerGrant(session_id=session_id)
        db.add(grant)
    grant.grant_id = flow.flow_id
    grant.expires_at = expires_at
    grant.ciphertext = _encrypt(binding, "grant", grant.grant_id, token=token, key=_private_pem(flow.key))
    grant.nonce_ciphertext = None
    db.delete(row)
    db.commit()


class DatabaseEvidenceStore:
    def __init__(self, db, config, tenant_id):
        self.db, self.config, self.tenant_id = db, config, tenant_id

    def get(self, session_id):
        _, identity, binding = _session_context(self.db, session_id, self.tenant_id, self.config)
        grant = self.db.get(NexusConsumerGrant, session_id, populate_existing=True)
        if not grant:
            event("consumer_grant", "grant_missing", outcome="reject")
            return None
        grant_id = grant.grant_id
        correlate_grant(grant_id)
        now = utc_now()
        remaining_ms = round((grant.expires_at - now).total_seconds() * 1000, 1)
        if grant.expires_at <= now:
            event("consumer_grant", "grant_expired", outcome="reject", grant_remaining_ms=remaining_ms)
            return None
        event("consumer_grant", "grant_live", grant_remaining_ms=remaining_ms)
        purpose = "grant"
        try:
            envelope = _decrypt(grant.ciphertext, binding, purpose, grant_id)
            purpose = "nonce"
            nonce = (_decrypt(grant.nonce_ciphertext, binding, purpose, grant_id)["value"]
                     if grant.nonce_ciphertext else None)
            purpose = "grant"
            token = envelope["token"]
            key = load_p256_pem(envelope["key"])
        except NexusDenied:
            event("grant_custody", "custody_binding_mismatch", outcome="reject", purpose=purpose)
            raise
        except Exception:
            event("grant_custody", "custody_unavailable", outcome="reject", purpose=purpose)
            raise
        event("grant_custody", "custody_loaded", has_cached_nonce=bool(nonce))
        return SessionEvidence(identity.identity_id, grant.expires_at, token,
                               partial(dpop_proof, key, access_token=token),
                               grant_id, ResourceNonce(nonce, partial(self._save_nonce, session_id, binding, grant_id)))

    def _save_nonce(self, session_id, binding, grant_id, nonce):
        result = self.db.execute(update(NexusConsumerGrant).where(
            NexusConsumerGrant.session_id == session_id, NexusConsumerGrant.grant_id == grant_id,
            NexusConsumerGrant.expires_at > utc_now(),
        ).values(nonce_ciphertext=_encrypt(binding, "nonce", grant_id, value=nonce)))
        self.db.commit()
        event("resource_nonce", "nonce_saved" if result.rowcount else "nonce_save_skipped")

    def is_current(self, session_id, evidence):
        grant = self.db.get(NexusConsumerGrant, session_id, populate_existing=True)
        if not grant:
            event("grant_fence", "grant_removed", outcome="reject")
            return False
        if grant.grant_id != evidence.grant_id:
            event("grant_fence", "grant_replaced", outcome="reject")
            return False
        if grant.expires_at <= utc_now():
            event("grant_fence", "grant_expired_during_check", outcome="reject")
            return False
        tenant = self.db.get(Tenant, self.tenant_id, populate_existing=True)
        if not (tenant and tenant.status == "active" and tenant.nexus_tenant_id == self.config.tenant_id):
            event("grant_fence", "grant_tenant_changed", outcome="reject")
            return False
        event("grant_fence", "grant_current")
        return True

    def invalidate(self, session_id, evidence):
        result = self.db.execute(delete(NexusConsumerGrant).where(
            NexusConsumerGrant.session_id == session_id, NexusConsumerGrant.grant_id == evidence.grant_id))
        self.db.commit()
        event("consumer_grant", "invalid_grant_removed" if result.rowcount else "grant_invalidation_skipped")


def purge_expired(db):
    now = utc_now()
    for model in (IsOidcFlow, NexusConsumerFlow, NexusConsumerGrant):
        db.execute(delete(model).where(model.expires_at <= now))
    db.commit()
