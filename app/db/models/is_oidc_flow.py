"""One-use server records for ordinary IS browser login and linking."""

from datetime import datetime

from sqlalchemy import CheckConstraint, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import UTCDateTime
from app.db.database import Base


class IsOidcFlow(Base):
    __tablename__ = "is_oidc_flows"
    __table_args__ = (CheckConstraint(
        "(purpose = 'login' AND session_id IS NULL) OR (purpose = 'link' AND session_id IS NOT NULL)",
        name="ck_is_oidc_flow_purpose",
    ),)

    state_hash: Mapped[str] = mapped_column(String(43), primary_key=True)
    cookie_binding: Mapped[str] = mapped_column(String(43))
    purpose: Mapped[str] = mapped_column(String(8))
    session_id: Mapped[str | None] = mapped_column(String(36))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
