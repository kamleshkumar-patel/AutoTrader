"""Integration tests for order reconciliation by tag, partial fills, and terminal release."""

from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from autotrader.core.database import Base
from autotrader.core.models import (
    BrokerOrder,
    BrokerState,
    ExitReservation,
    ProposedOrder,
    RunMode,
    TradeAction,
)
from autotrader.core.reconciliation import reconcile_by_tag, reconcile_open_orders
from autotrader.integrations.kite import KiteAdapter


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


def test_reconcile_by_tag_finds_timed_out_order(test_db: Session) -> None:
    order = ProposedOrder(
        signal_id=uuid4(),
        symbol="SUNPHARMA",
        exchange="NSE",
        action=TradeAction.BUY,
        quantity=20,
        limit_price=Decimal("1750.00"),
        mode=RunMode.LIVE,
    )
    test_db.add(order)
    test_db.commit()

    tag = KiteAdapter.broker_tag(order.id)
    mock_kite = MagicMock()
    mock_kite._client.orders.return_value = [
        {
            "order_id": "24010100012345",
            "tag": tag,
            "status": "OPEN",
            "quantity": 20,
            "filled_quantity": 0,
        }
    ]

    reconciled = reconcile_by_tag(mock_kite, test_db, order)
    assert reconciled is not None
    assert reconciled.broker_order_id == "24010100012345"
    assert reconciled.state == BrokerState.OPEN
    assert reconciled.filled_quantity == 0
    assert reconciled.pending_quantity == 20


def test_reconcile_open_orders_updates_partial_and_complete(test_db: Session) -> None:
    order = ProposedOrder(
        signal_id=uuid4(),
        symbol="CIPLA",
        exchange="NSE",
        action=TradeAction.SELL,
        quantity=50,
        limit_price=Decimal("1400.00"),
        mode=RunMode.LIVE,
    )
    test_db.add(order)
    test_db.flush()

    reservation = ExitReservation(
        proposed_order_id=order.id,
        exchange="NSE",
        symbol="CIPLA",
        reserved_quantity=50,
    )
    test_db.add(reservation)

    broker_order = BrokerOrder(
        proposed_order_id=order.id,
        broker_order_id="24010100099999",
        broker_tag=KiteAdapter.broker_tag(order.id),
        state=BrokerState.SUBMITTED,
        filled_quantity=0,
        pending_quantity=50,
    )
    test_db.add(broker_order)
    test_db.commit()

    # 1. Partial fill report
    mock_kite = MagicMock()
    mock_kite._client.orders.return_value = [
        {
            "order_id": "24010100099999",
            "status": "OPEN",
            "quantity": 50,
            "filled_quantity": 20,
        }
    ]
    updated = reconcile_open_orders(mock_kite, test_db)
    assert len(updated) == 1
    assert updated[0].state == BrokerState.PARTIAL
    assert updated[0].filled_quantity == 20
    assert updated[0].pending_quantity == 30
    assert reservation.released_at is None  # Still active

    # 2. Complete fill report -> releases reservation
    mock_kite._client.orders.return_value = [
        {
            "order_id": "24010100099999",
            "status": "COMPLETE",
            "quantity": 50,
            "filled_quantity": 50,
        }
    ]
    updated2 = reconcile_open_orders(mock_kite, test_db)
    assert len(updated2) == 1
    assert updated2[0].state == BrokerState.COMPLETE
    assert reservation.released_at is not None  # Released!
