"""Tests for exchange market calendar fail-closed behavior."""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from autotrader.core.market_calendar import (
    CalendarUnavailableError,
    ExchangeCalendar,
    default_calendar,
)

_INDIA = ZoneInfo("Asia/Kolkata")


def test_weekday_session_returns_standard_hours() -> None:
    cal = default_calendar()
    # Wednesday 2026-11-18 is a normal weekday
    test_date = date(2026, 11, 18)
    session = cal.session_for("NSE", test_date)
    assert session.trading_date == test_date
    assert session.opens_at == datetime.combine(test_date, time(9, 15), tzinfo=_INDIA)
    assert session.closes_at == datetime.combine(test_date, time(15, 30), tzinfo=_INDIA)
    assert session.source == "NSE-OFFICIAL-2026"
    assert session.effective_through >= test_date


def test_weekend_raises_unavailable() -> None:
    cal = default_calendar()
    # Sunday 2026-11-22
    sunday = date(2026, 11, 22)
    with pytest.raises(CalendarUnavailableError, match="Not a trading day"):
        cal.session_for("NSE", sunday)


def test_holiday_raises_unavailable() -> None:
    cal = ExchangeCalendar(
        source="TEST",
        effective_through=date(2026, 12, 31),
        holidays={date(2026, 1, 26)},
    )
    with pytest.raises(CalendarUnavailableError, match="Trading holiday"):
        cal.session_for("NSE", date(2026, 1, 26))


def test_stale_calendar_fails_closed() -> None:
    cal = ExchangeCalendar(
        source="TEST",
        effective_through=date(2025, 12, 31),
        holidays=set(),
    )
    # Date after effective_through
    with pytest.raises(CalendarUnavailableError, match="stale or uncertain"):
        cal.session_for("NSE", date(2026, 1, 5))


def test_unsupported_exchange_fails_closed() -> None:
    cal = default_calendar()
    with pytest.raises(CalendarUnavailableError, match="Unsupported exchange"):
        cal.session_for("NYSE", date(2026, 11, 18))


def test_market_close_for_timestamp() -> None:
    cal = default_calendar()
    dt = datetime(2026, 11, 18, 10, 0, tzinfo=_INDIA)
    close_at = cal.market_close_for("NSE", dt)
    assert close_at == datetime(2026, 11, 18, 15, 30, tzinfo=_INDIA)
