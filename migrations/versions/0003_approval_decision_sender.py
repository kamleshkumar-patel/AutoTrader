"""Record the sender for each one-time approval decision."""

from alembic import op
import sqlalchemy as sa

revision = "0003_approval_sender"
down_revision = "0002_exit_reservations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("approval_requests", sa.Column("decision_sender", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("approval_requests", "decision_sender")
