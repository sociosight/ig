"""Store ordinary IS callback routing state on the server."""

from alembic import op
import sqlalchemy as sa

from app.core.time import UTCDateTime

revision = "1a0021000021"
down_revision = "1a0020000020"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "is_oidc_flows",
        sa.Column("state_hash", sa.String(43), primary_key=True),
        sa.Column("cookie_binding", sa.String(43), nullable=False),
        sa.Column("purpose", sa.String(8), nullable=False),
        sa.Column("session_id", sa.String(36)),
        sa.Column("expires_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint(
            "(purpose = 'login' AND session_id IS NULL) OR (purpose = 'link' AND session_id IS NOT NULL)",
            name="ck_is_oidc_flow_purpose",
        ),
    )
    op.create_index("ix_is_oidc_flows_expires_at", "is_oidc_flows", ["expires_at"])


def downgrade():
    op.drop_table("is_oidc_flows")
