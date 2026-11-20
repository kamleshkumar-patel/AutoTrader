"""Unit tests for deterministic order policy, tick snapping, and sizing."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from autotrader.core.models import RunMode, Scanner, TradeAction
from autotrader.core.order_policy import (
    OrderPolicyError,
    Quote,
    limit_price,
    prepare_order,
)
from autotrader.core.portfolio import PositionSnapshot


def _fresh_quote(
    last_price: Decimal = Decimal("1000.00"),
    tick_size: Decimal = Decimal("0.05"),
    lower: Decimal | None = None,
    upper: Decimal | None = None,
) -> Quote:
    lower_val = lower if lower is not None else (last_price * Decimal("0.8")).quantize(tick_size)
    upper_val = upper if upper is not None else (last_price * Decimal("1.2")).quantize(tick_size)
    return Quote(
        last_price=last_price,
        tick_size=tick_size,
        lower_circuit=lower_val,
        upper_circuit=upper_val,
        observed_at=datetime.now(UTC),
    )


def test_limit_price_snaps_to_tick_buy() -> None:
    quote = _fresh_quote(last_price=Decimal("100.02"), tick_size=Decimal("0.05"))
    # +0.5% on 100.02 = 100.5201 -> round up to next 0.05 tick = 100.55
    price = limit_price(TradeAction.BUY, quote, Decimal("0.5"))
    assert price == Decimal("100.55")


def test_limit_price_snaps_to_tick_sell() -> None:
    quote = _fresh_quote(last_price=Decimal("100.02"), tick_size=Decimal("0.05"))
    # -0.5% on 100.02 = 99.5199 -> round down to previous 0.05 tick = 99.50
    price = limit_price(TradeAction.SELL, quote, Decimal("0.5"))
    assert price == Decimal("99.50")


def test_stale_quote_rejected() -> None:
    stale_quote = Quote(
        last_price=Decimal("500"),
        tick_size=Decimal("0.05"),
        lower_circuit=Decimal("400"),
        upper_circuit=Decimal("600"),
        observed_at=datetime(2020, 1, 1, tzinfo=UTC),
    )
    with pytest.raises(OrderPolicyError, match="stale"):
        limit_price(TradeAction.BUY, stale_quote, Decimal("0.1"))


def test_circuit_limit_exceeded_rejected() -> None:
    quote = _fresh_quote(last_price=Decimal("1095.00"), upper=Decimal("1100.00"))
    # +2% buffer pushes price above 1100 upper circuit
    with pytest.raises(OrderPolicyError, match="price band"):
        limit_price(TradeAction.BUY, quote, Decimal("2.0"))


def test_prepare_order_buy_floors_budget() -> None:
    scanner = Scanner(
        action=TradeAction.BUY,
        exchange="NSE",
        rupee_amount=Decimal("10000.00"),
        price_buffer_percent=Decimal("0.0"),
    )
    quote = _fresh_quote(last_price=Decimal("333.33"), tick_size=Decimal("0.05"))
    # 10000 / 333.35 = 29.998 -> 29 shares
    terms = prepare_order(scanner, "INFY", quote, None, RunMode.DRY_RUN)
    assert terms.quantity == 29
    assert Decimal(terms.quantity) * terms.limit_price <= Decimal("10000.00")


def test_prepare_order_buy_insufficient_budget() -> None:
    scanner = Scanner(
        action=TradeAction.BUY,
        exchange="NSE",
        rupee_amount=Decimal("100.00"),
        price_buffer_percent=Decimal("0.0"),
    )
    quote = _fresh_quote(last_price=Decimal("1500.00"))
    with pytest.raises(OrderPolicyError, match="cannot buy one share"):
        prepare_order(scanner, "TCS", quote, None, RunMode.DRY_RUN)


def test_prepare_order_sell_full_available() -> None:
    scanner = Scanner(
        action=TradeAction.SELL,
        exchange="NSE",
        price_buffer_percent=Decimal("0.0"),
    )
    quote = _fresh_quote(last_price=Decimal("1000.00"))
    pos = PositionSnapshot(
        exchange="NSE",
        symbol="SBIN",
        settled_quantity=100,
        t1_quantity=20,
        holding_used_quantity=10,
        cnc_day_net_quantity=0,
        open_sell_remaining=15,
        unsubmitted_exit_reservations=5,
    )
    # Available = (100 + 20 - 10) - (15 + 5) = 110 - 20 = 90
    terms = prepare_order(scanner, "SBIN", quote, pos, RunMode.DRY_RUN)
    assert terms.quantity == 90


def test_prepare_order_ppb_percentage() -> None:
    scanner = Scanner(
        action=TradeAction.PPB,
        exchange="NSE",
        ppb_percent=Decimal("50.00"),
        price_buffer_percent=Decimal("0.0"),
    )
    quote = _fresh_quote(last_price=Decimal("500.00"))
    pos = PositionSnapshot(
        exchange="NSE",
        symbol="ITC",
        settled_quantity=55,
        t1_quantity=0,
        holding_used_quantity=0,
        cnc_day_net_quantity=0,
        open_sell_remaining=0,
        unsubmitted_exit_reservations=0,
    )
    # 55 * 50% = 27.5 -> 27 shares
    terms = prepare_order(scanner, "ITC", quote, pos, RunMode.DRY_RUN)
    assert terms.quantity == 27
