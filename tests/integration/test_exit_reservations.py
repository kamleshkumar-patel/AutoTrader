"""Integration tests for concurrent exit reservations and availability bounds."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from autotrader.core.database import Base
from autotrader.core.models import (
    ExitReservation,
    ProposedOrder,
    RunMode,
    Scanner,
    TradeAction,
)
from autotrader.core.order_policy import OrderPolicyError, Quote, prepare_order
from autotrader.core.portfolio import PositionSnapshot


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


def test_concurrent_exit_reservations_cannot_exceed_available_long(test_db: Session) -> None:
    # Starting holdings: 100 shares of HDFCBANK
    scanner_sell = Scanner(
        name="Exit Scanner",
        action=TradeAction.SELL,
        exchange="NSE",
        price_buffer_percent=Decimal("0.0"),
    )
    quote = Quote(
        last_price=Decimal("1600.00"),
        tick_size=Decimal("0.05"),
        lower_circuit=Decimal("1400.00"),
        upper_circuit=Decimal("1800.00"),
        observed_at=datetime.now(UTC),
    )

    # 1. First exit signal for 60 shares
    pos1 = PositionSnapshot(
        exchange="NSE",
        symbol="HDFCBANK",
        settled_quantity=100,
        t1_quantity=0,
        holding_used_quantity=0,
        cnc_day_net_quantity=0,
        open_sell_remaining=0,
        unsubmitted_exit_reservations=0,
    )
    terms1 = prepare_order(scanner_sell, "HDFCBANK", quote, pos1, RunMode.DRY_RUN)
    assert terms1.quantity == 100

    # Reserve 60 shares
    order1 = ProposedOrder(
        signal_id=uuid4(),
        symbol="HDFCBANK",
        exchange="NSE",
        action=TradeAction.SELL,
        quantity=60,
        limit_price=terms1.limit_price,
        mode=RunMode.DRY_RUN,
    )
    test_db.add(order1)
    test_db.flush()
    res1 = ExitReservation(
        proposed_order_id=order1.id,
        exchange="NSE",
        symbol="HDFCBANK",
        reserved_quantity=60,
    )
    test_db.add(res1)
    test_db.commit()

    # 2. Second exit signal arrives: snapshot must reflect the 60 reserved shares
    pos2 = PositionSnapshot(
        exchange="NSE",
        symbol="HDFCBANK",
        settled_quantity=100,
        t1_quantity=0,
        holding_used_quantity=0,
        cnc_day_net_quantity=0,
        open_sell_remaining=0,
        unsubmitted_exit_reservations=60,
    )
    terms2 = prepare_order(scanner_sell, "HDFCBANK", quote, pos2, RunMode.DRY_RUN)
    # Available long is now strictly 40 shares
    assert terms2.quantity == 40

    # 3. Third signal when all 100 shares are reserved -> must fail closed
    pos3 = PositionSnapshot(
        exchange="NSE",
        symbol="HDFCBANK",
        settled_quantity=100,
        t1_quantity=0,
        holding_used_quantity=0,
        cnc_day_net_quantity=0,
        open_sell_remaining=0,
        unsubmitted_exit_reservations=100,
    )
    with pytest.raises(OrderPolicyError, match="no available long quantity"):
        prepare_order(scanner_sell, "HDFCBANK", quote, pos3, RunMode.DRY_RUN)
