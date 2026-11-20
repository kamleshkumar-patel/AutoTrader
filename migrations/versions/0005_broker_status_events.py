"""Deduplicate repeated broker status callbacks."""

import sqlalchemy as sa
from alembic import op

revision = "0005_broker_status_events"
down_revision = "0004_broker_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "broker_status_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("broker_order_id", sa.Uuid(), nullable=False),
        sa.Column("identity_digest", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("filled_quantity", sa.Integer(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["broker_order_id"], ["broker_orders.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("broker_order_id", "identity_digest"),
    )
    op.create_index(
        "ix_broker_status_events_broker_order_id", "broker_status_events", ["broker_order_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_broker_status_events_broker_order_id", table_name="broker_status_events")
    op.drop_table("broker_status_events")
