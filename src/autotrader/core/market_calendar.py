"""Fail-closed interface for exchange sessions and market-close expiry."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol


class CalendarUnavailableError(ValueError):
    """No fresh authoritative calendar entry is available for the date."""


@dataclass(frozen=True, slots=True)
class Session:
    trading_date: date
    opens_at: datetime
    closes_at: datetime
    source: str
    effective_through: date


class TradingCalendar(Protocol):
    def session_for(self, exchange: str, trading_date: date) -> Session:
        """Return an authoritative, current session or raise when uncertain."""

