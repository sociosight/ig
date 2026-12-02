"""One-use routing and browser binding for the shared IS OAuth callback."""

from datetime import timedelta
import hmac
import re

from sqlalchemy import delete

from app.auth.nexus_crypto import hash_b64
from app.core.time import utc_now
from app.db.models import IsOidcFlow

FLOW_TTL = timedelta(minutes=10)


def state_hash(value):
    return hash_b64(value) if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{43}", value) else None


def _cookie_binding(nonce, verifier):
    if isinstance(nonce, str) and re.fullmatch(r"[A-Za-z0-9_-]{43}", nonce) and isinstance(verifier, str) and re.fullmatch(
        r"[A-Za-z0-9_.~-]{43,128}", verifier,
    ):
        return hash_b64(f"{nonce}:{verifier}")
    return None


def start_transaction(db, *, state, nonce, verifier, purpose, session_id=None):
    db.add(IsOidcFlow(state_hash=state_hash(state), cookie_binding=_cookie_binding(nonce, verifier),
                      purpose=purpose, session_id=session_id, expires_at=utc_now() + FLOW_TTL))
    db.commit()


def claim_transaction(db, row, *, nonce, verifier, session_id):
    binding = _cookie_binding(nonce, verifier)
    if (not binding or not hmac.compare_digest(row.cookie_binding, binding)
            or row.purpose not in {"login", "link"}
            or (row.purpose == "link" and (session_id is None or row.session_id != session_id))):
        return None
    purpose = row.purpose
    consumed = db.execute(delete(IsOidcFlow).where(
        IsOidcFlow.state_hash == row.state_hash, IsOidcFlow.cookie_binding == binding,
        IsOidcFlow.expires_at > utc_now(),
    )).rowcount == 1
    if not consumed:
        return None
    db.commit()
    return purpose
