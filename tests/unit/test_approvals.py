"""Unit tests for WhatsApp approval state transitions and callback idempotency."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from autotrader.core.approvals import ApprovalError, decide, enqueue_approval
from autotrader.core.database import Base
from autotrader.core.models import (
    ApprovalState,
    ProposedOrder,
    RunMode,
    TradeAction,
)


@pytest.fixture
def test_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session = Session(bind=engine)
    yield session
    session.close()


def _create_order(db: Session, mode: RunMode = RunMode.DRY_RUN) -> ProposedOrder:
    order = ProposedOrder(
        signal_id=uuid4(),
        symbol="BAJFINANCE",
        exchange="NSE",
        action=TradeAction.BUY,
        quantity=5,
        limit_price=Decimal("7000.00"),
        mode=mode,
    )
    db.add(order)
    db.flush()
    return order


def test_enqueue_approval_creates_record(test_db: Session) -> None:
    order = _create_order(test_db)
    expiry = datetime.now(UTC) + timedelta(hours=4)
    approval = enqueue_approval(test_db, order, expiry)

    assert approval.order_id == order.id
    assert approval.state == ApprovalState.PENDING
    assert approval.expires_at == expiry


def test_decide_approval_approved_dry_run(test_db: Session) -> None:
    order = _create_order(test_db, mode=RunMode.DRY_RUN)
    expiry = datetime.now(UTC) + timedelta(hours=1)
    approval = enqueue_approval(test_db, order, expiry)
    test_db.commit()

    decided = decide(
        test_db,
        approval.id,
        callback_message_id="msg_123",
        sender="+919876543210",
        approved=True,
    )
    assert decided.state == ApprovalState.SIMULATED
    assert decided.decision_sender == "+919876543210"


def test_decide_approval_expired_rejected(test_db: Session) -> None:
    order = _create_order(test_db)
    past_expiry = datetime.now(UTC) - timedelta(minutes=5)
    approval = enqueue_approval(test_db, order, past_expiry)
    test_db.commit()

    with pytest.raises(ApprovalError, match="expired"):
        decide(
            test_db,
            approval.id,
            callback_message_id="msg_456",
            sender="+919876543210",
            approved=True,
        )


def test_decide_duplicate_callback_rejected(test_db: Session) -> None:
    order = _create_order(test_db)
    expiry = datetime.now(UTC) + timedelta(hours=1)
    approval = enqueue_approval(test_db, order, expiry)
    test_db.commit()

    decide(test_db, approval.id, "msg_unique_1", "+919876543210", True)

    with pytest.raises(ApprovalError, match="not pending"):
        decide(test_db, approval.id, "msg_unique_2", "+919876543210", True)
