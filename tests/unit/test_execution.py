"""Tests for order execution lifecycle and fail-safe handling."""

from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from autotrader.core.config import Settings
from autotrader.core.database import Base
from autotrader.core.execution import execute_order
from autotrader.core.market_calendar import ExchangeCalendar
from autotrader.core.models import (
    BrokerState,
    ProposedOrder,
    RunMode,
    Scanner,
    SignalInbox,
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


@pytest.fixture
def open_calendar() -> ExchangeCalendar:
    mock_cal = MagicMock(spec=ExchangeCalendar)
    mock_cal.is_trading_session.return_value = True
    return mock_cal


def _create_signal(db: Session, symbol: str) -> SignalInbox:
    scanner = Scanner(
        name=f"Scanner-{uuid4().hex[:8]}",
        action=TradeAction.BUY,
        exchange="NSE",
        symbol_field="symbol",
        secret_digest=uuid4().hex,
        enabled=True,
    )
    db.add(scanner)
    db.flush()
    signal = SignalInbox(
        scanner_id=scanner.id,
        trading_day="2026-11-18",
        identity_digest=uuid4().hex,
        symbol=symbol,
        raw_payload={"symbol": symbol},
        status="ACCEPTED",
    )
    db.add(signal)
    db.flush()
    return signal


def test_dry_run_execution_records_simulation_without_broker_call(
    test_db: Session, open_calendar: ExchangeCalendar
) -> None:
    settings = Settings(global_pause=False, live_enabled=False)
    signal = _create_signal(test_db, "RELIANCE")
    order = ProposedOrder(
        signal_id=signal.id,
        symbol="RELIANCE",
        exchange="NSE",
        action=TradeAction.BUY,
        quantity=10,
        limit_price=Decimal("2500.00"),
        mode=RunMode.DRY_RUN,
    )
    test_db.add(order)
    test_db.commit()

    mock_kite = MagicMock()
    broker_order = execute_order(
        test_db, order.id, settings, calendar=open_calendar, kite=mock_kite
    )

    assert broker_order.state == BrokerState.COMPLETE
    assert broker_order.filled_quantity == 10
    assert broker_order.broker_order_id.startswith("SIM-")
    mock_kite.place_limit_order.assert_not_called()


def test_global_pause_blocks_execution(test_db: Session, open_calendar: ExchangeCalendar) -> None:
    settings = Settings(global_pause=True, live_enabled=False)
    signal = _create_signal(test_db, "INFY")
    order = ProposedOrder(
        signal_id=signal.id,
        symbol="INFY",
        exchange="NSE",
        action=TradeAction.BUY,
        quantity=5,
        limit_price=Decimal("1500.00"),
        mode=RunMode.DRY_RUN,
    )
    test_db.add(order)
    test_db.commit()

    mock_kite = MagicMock()
    broker_order = execute_order(
        test_db, order.id, settings, calendar=open_calendar, kite=mock_kite
    )

    assert broker_order.state == BrokerState.BLOCKED
    assert "pause" in broker_order.status_message.lower()
    mock_kite.place_limit_order.assert_not_called()
