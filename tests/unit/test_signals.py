"""Unit tests for signal intake, symbol normalization, and digest stability."""

import pytest

from autotrader.core.models import TradeAction
from autotrader.core.signals import (
    SignalValidationError,
    normalize_symbol,
    read_field,
    stable_digest,
    trading_day,
)


def test_normalize_symbol_valid() -> None:
    assert normalize_symbol("reliance") == "RELIANCE"
    assert normalize_symbol("M&M") == "M&M"
    assert normalize_symbol("TATAMOTORS-DVR") == "TATAMOTORS-DVR"
    assert normalize_symbol("TCS.EQ") == "TCS.EQ"


def test_normalize_symbol_invalid() -> None:
    with pytest.raises(SignalValidationError):
        normalize_symbol("")
    with pytest.raises(SignalValidationError):
        normalize_symbol("   ")
    with pytest.raises(SignalValidationError):
        normalize_symbol(12345)
    with pytest.raises(SignalValidationError):
        normalize_symbol("BAD SYMBOL WITH SPACES")


def test_read_field_nested() -> None:
    payload = {"trigger": {"data": {"symbol": "INFY", "price": 1800}}}
    assert read_field(payload, "trigger.data.symbol") == "INFY"
    assert read_field(payload, "trigger.data.price") == 1800
    assert read_field(payload, "nonexistent.field") is None


def test_stable_digest_is_deterministic() -> None:
    d1 = stable_digest("scan-1", "RELIANCE", TradeAction.BUY, {"time": "09:15", "id": 101})
    d2 = stable_digest("scan-1", "RELIANCE", TradeAction.BUY, {"id": 101, "time": "09:15"})
    assert d1 == d2
    assert len(d1) == 64

    d3 = stable_digest("scan-1", "RELIANCE", TradeAction.SELL, {"time": "09:15", "id": 101})
    assert d1 != d3


def test_trading_day_format() -> None:
    td = trading_day()
    assert len(td) == 10
    assert td[4] == "-" and td[7] == "-"
