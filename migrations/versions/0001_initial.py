"""Create durable workflow tables."""

from alembic import op

from autotrader.core.database import Base
from autotrader.core import models  # noqa: F401

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    names = (
        "scanners",
        "signal_inbox",
        "proposed_orders",
        "approval_requests",
        "broker_orders",
        "audit_events",
        "outbox_events",
    )
    Base.metadata.create_all(bind=bind, tables=[Base.metadata.tables[name] for name in names])


def downgrade() -> None:
    bind = op.get_bind()
    names = (
        "scanners",
        "signal_inbox",
        "proposed_orders",
        "approval_requests",
        "broker_orders",
        "audit_events",
        "outbox_events",
    )
    Base.metadata.drop_all(bind=bind, tables=[Base.metadata.tables[name] for name in reversed(names)])

