from datetime import datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import NexusConsumerFlow, NexusConsumerGrant, UserSession


SESSION_TTL_DAYS = 30


def _hash_token(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def create_session(
    db: Session,
    *,
    user_id: str,
    oidc_identity_id: str | None = None,
) -> tuple[UserSession, str]:
    token = token_urlsafe(32)

    session = UserSession(
        session_id=str(uuid4()),
        user_id=user_id,
        oidc_identity_id=oidc_identity_id,
        token_hash=_hash_token(token),
        created_at=datetime.utcnow(),
        expires_at=datetime.utcnow()
        + timedelta(days=SESSION_TTL_DAYS),
        revoked_at=None,
    )

    db.add(session)
    db.commit()
    db.refresh(session)

    return session, token


def get_session_by_token(
    db: Session,
    token: str,
) -> UserSession | None:
    token_hash = _hash_token(token)

    return db.scalar(
        select(UserSession).where(
            UserSession.token_hash == token_hash
        )
    )


def revoke_session(
    db: Session,
    session: UserSession,
) -> None:
    # Serialize with Consumer flow start and callback persistence.
    session = db.scalar(select(UserSession).where(UserSession.session_id == session.session_id)
                        .with_for_update().execution_options(populate_existing=True))
    if session is None:
        return
    session.revoked_at = datetime.utcnow()
    if session.oidc_identity_id is not None:
        for model in (NexusConsumerFlow, NexusConsumerGrant):
            db.execute(delete(model).where(model.session_id == session.session_id))

    db.commit()


def is_session_active(
    session: UserSession,
) -> bool:
    now = datetime.utcnow()

    return (
        session.revoked_at is None
        and session.expires_at > now
    )