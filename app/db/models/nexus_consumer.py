"""Server-only Consumer flow and grant state."""

from datetime import datetime

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import UTCDateTime
from app.db.database import Base


class NexusConsumerFlow(Base):
    __tablename__ = "nexus_consumer_flows"

    session_id: Mapped[str] = mapped_column(ForeignKey("user_sessions.session_id", ondelete="CASCADE"), primary_key=True)
    flow_id: Mapped[str] = mapped_column(String(36))
    state_hash: Mapped[str] = mapped_column(String(43))
    nonce_hash: Mapped[str] = mapped_column(String(43))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    ciphertext: Mapped[str | None] = mapped_column(Text)


class NexusConsumerGrant(Base):
    __tablename__ = "nexus_consumer_grants"

    session_id: Mapped[str] = mapped_column(ForeignKey("user_sessions.session_id", ondelete="CASCADE"), primary_key=True)
    grant_id: Mapped[str] = mapped_column(String(36))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    ciphertext: Mapped[str] = mapped_column(Text)
    nonce_ciphertext: Mapped[str | None] = mapped_column(Text)
