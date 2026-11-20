"""Unit tests for portfolio position snapshots and exit reservations."""

import pytest

from autotrader.core.portfolio import PortfolioUncertainError, PositionSnapshot


def test_available_long_quantity_basic() -> None:
    pos = PositionSnapshot(
        exchange="NSE",
        symbol="TATASTEEL",
        settled_quantity=100,
        t1_quantity=0,
        holding_used_quantity=0,
        cnc_day_net_quantity=0,
        open_sell_remaining=0,
    )
    assert pos.available_long_quantity() == 100


def test_available_long_includes_day_cnc_net() -> None:
    pos = PositionSnapshot(
        exchange="NSE",
        symbol="TATASTEEL",
        settled_quantity=50,
        t1_quantity=10,
        holding_used_quantity=0,
        cnc_day_net_quantity=20,  # bought 20 today
        open_sell_remaining=10,
        unsubmitted_exit_reservations=5,
    )
    # Gross = 50 + 10 - 0 + 20 = 80; Reserved = 10 + 5 = 15; Available = 65
    assert pos.available_long_quantity() == 65


def test_negative_quantity_raises_uncertain() -> None:
    pos = PositionSnapshot(
        exchange="NSE",
        symbol="TATASTEEL",
        settled_quantity=-5,
        t1_quantity=0,
        holding_used_quantity=0,
        cnc_day_net_quantity=0,
        open_sell_remaining=0,
    )
    with pytest.raises(PortfolioUncertainError, match="negative"):
        pos.available_long_quantity()


def test_incomplete_snapshot_raises_uncertain() -> None:
    pos = PositionSnapshot(
        exchange="NSE",
        symbol="TATASTEEL",
        settled_quantity=10,
        t1_quantity=0,
        holding_used_quantity=0,
        cnc_day_net_quantity=0,
        open_sell_remaining=0,
        complete=False,
    )
    with pytest.raises(PortfolioUncertainError, match="incomplete"):
        pos.available_long_quantity()
