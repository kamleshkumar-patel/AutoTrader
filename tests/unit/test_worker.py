"""Tests for the outbox event worker."""

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from autotrader.core.config import Settings
from autotrader.core.database import Base
from autotrader.core.market_calendar import ExchangeCalendar
from autotrader.core.models import (
    ApprovalRequest,
    ApprovalState,
    OutboxEvent,
    Scanner,
    SignalInbox,
    TradeAction,
)
from autotrader.core.order_policy import Quote
from autotrader.worker import process_signal_received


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
    mock_cal.market_close_for.return_value = datetime(2026, 11, 18, 15, 30, tzinfo=UTC)
    return mock_cal


def test_process_signal_creates_proposed_order_and_enqueues_approval(
    test_db: Session, open_calendar: ExchangeCalendar
) -> None:
    settings = Settings(global_pause=False, live_enabled=False, approval_bypass_enabled=False)
    scanner = Scanner(
        name="Breakout-1",
        action=TradeAction.BUY,
        exchange="NSE",
        symbol_field="symbol",
        secret_digest="secret1",
        rupee_amount=Decimal("10000"),
        price_buffer_percent=Decimal("0.5"),
        enabled=True,
    )
    test_db.add(scanner)
    test_db.flush()

    signal = SignalInbox(
        scanner_id=scanner.id,
        trading_day="2026-11-18",
        identity_digest="digest1",
        symbol="TCS",
        raw_payload={"symbol": "TCS"},
        status="ACCEPTED",
    )
    test_db.add(signal)
    test_db.commit()

    mock_kite = MagicMock()
    mock_kite.quote.return_value = Quote(
        last_price=Decimal("3500.00"),
        tick_size=Decimal("0.05"),
        lower_circuit=Decimal("3000.00"),
        upper_circuit=Decimal("4000.00"),
        observed_at=datetime.now(UTC),
    )

    proposed = process_signal_received(
        test_db,
        {"signal_id": str(signal.id)},
        settings,
        calendar=open_calendar,
        kite=mock_kite,
    )

    assert proposed is not None
    assert proposed.symbol == "TCS"
    assert proposed.action == TradeAction.BUY
    assert proposed.quantity == 2  # 10000 / ~3517.50 = 2 shares

    approval = test_db.query(ApprovalRequest).filter_by(order_id=proposed.id).first()
    assert approval is not None
    assert approval.state == ApprovalState.PENDING


def test_process_signal_with_approval_bypass_directly_executes(
    test_db: Session, open_calendar: ExchangeCalendar
) -> None:
    settings = Settings(global_pause=False, live_enabled=False, approval_bypass_enabled=True)
    scanner = Scanner(
        name="Breakout-Bypass",
        action=TradeAction.BUY,
        exchange="NSE",
        symbol_field="symbol",
        secret_digest="secret2",
        rupee_amount=Decimal("5000"),
        price_buffer_percent=Decimal("0.0"),
        enabled=True,
    )
    test_db.add(scanner)
    test_db.flush()

    signal = SignalInbox(
        scanner_id=scanner.id,
        trading_day="2026-11-18",
        identity_digest="digest2",
        symbol="WIPRO",
        raw_payload={"symbol": "WIPRO"},
        status="ACCEPTED",
    )
    test_db.add(signal)
    test_db.commit()

    mock_kite = MagicMock()
    mock_kite.quote.return_value = Quote(
        last_price=Decimal("500.00"),
        tick_size=Decimal("0.05"),
        lower_circuit=Decimal("400.00"),
        upper_circuit=Decimal("600.00"),
        observed_at=datetime.now(UTC),
    )

    proposed = process_signal_received(
        test_db,
        {"signal_id": str(signal.id)},
        settings,
        calendar=open_calendar,
        kite=mock_kite,
    )

    assert proposed is not None
    outbox = test_db.query(OutboxEvent).filter_by(topic="order.simulated").first()
    assert outbox is not None
    assert outbox.payload["order_id"] == str(proposed.id)
