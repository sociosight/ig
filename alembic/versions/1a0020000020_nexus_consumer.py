"""Add server-side IG Consumer flow, grant and work provenance."""

import sqlalchemy as sa
from alembic import op

from app.core.time import UTCDateTime

revision = "1a0020000020"
down_revision = "1a0014000014"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("user_sessions") as batch:
        batch.add_column(sa.Column("oidc_identity_id", sa.String(36)))
        batch.create_foreign_key("fk_session_oidc_identity", "user_identities", ["oidc_identity_id"], ["identity_id"])
    for table in ("jobs", "media_workflows"):
        op.add_column(table, sa.Column("origin_session_id", sa.String(36)))
        op.add_column(table, sa.Column("origin_nexus_tenant_id", sa.String(36)))
    for table, id_column in (("nexus_consumer_flows", "flow_id"), ("nexus_consumer_grants", "grant_id")):
        is_flow = id_column == "flow_id"
        bindings = [sa.Column("state_hash", sa.String(43), nullable=False),
                    sa.Column("nonce_hash", sa.String(43), nullable=False)] if is_flow else [sa.Column("nonce_ciphertext", sa.Text())]
        op.create_table(
            table,
            sa.Column("session_id", sa.String(36), sa.ForeignKey("user_sessions.session_id", ondelete="CASCADE"),
                      primary_key=True),
            sa.Column(id_column, sa.String(36), nullable=False),
            sa.Column("expires_at", UTCDateTime(), nullable=False),
            sa.Column("ciphertext", sa.Text(), nullable=is_flow),
            *bindings,
        )
        op.create_index(f"ix_{table}_expires_at", table, ["expires_at"])


def downgrade():
    for table in ("nexus_consumer_grants", "nexus_consumer_flows"):
        op.drop_table(table)
    for table in ("media_workflows", "jobs"):
        op.drop_column(table, "origin_nexus_tenant_id")
        op.drop_column(table, "origin_session_id")
    with op.batch_alter_table("user_sessions") as batch:
        batch.drop_constraint("fk_session_oidc_identity", type_="foreignkey")
        batch.drop_column("oidc_identity_id")
