"""Add transactional exit reservations."""

import sqlalchemy as sa
from alembic import op

revision = "0002_exit_reservations"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "exit_reservations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("proposed_order_id", sa.Uuid(), nullable=False),
        sa.Column("exchange", sa.String(length=3), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("reserved_quantity", sa.Integer(), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["proposed_order_id"], ["proposed_orders.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("proposed_order_id"),
    )


def downgrade() -> None:
    op.drop_table("exit_reservations")
