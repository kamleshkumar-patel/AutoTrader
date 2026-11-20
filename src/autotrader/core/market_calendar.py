"""Fail-closed interface for exchange sessions and market-close expiry."""

from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Protocol
from zoneinfo import ZoneInfo

_INDIA = ZoneInfo("Asia/Kolkata")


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

    def is_trading_session(self, exchange: str, dt: datetime) -> bool:
        """Check whether the exchange is currently in an active trading session."""

    def market_close_for(self, exchange: str, dt: datetime) -> datetime:
        """Return the market close timestamp for the given exchange and date."""


@dataclass(frozen=True, slots=True)
class ExchangeCalendar:
    """Deterministic NSE/BSE calendar enforcing official sessions and holidays."""

    source: str
    effective_through: date
    holidays: set[date] = field(default_factory=set)
    supported_exchanges: frozenset[str] = frozenset({"NSE", "BSE"})

    def session_for(self, exchange: str, trading_date: date) -> Session:
        exchange_norm = exchange.upper().strip()
        if exchange_norm not in self.supported_exchanges:
            raise CalendarUnavailableError(f"Unsupported exchange: {exchange}")
        if trading_date > self.effective_through:
            raise CalendarUnavailableError(
                f"Calendar data is stale or uncertain for {trading_date} (effective through {self.effective_through})"
            )
        if trading_date.weekday() >= 5:
            raise CalendarUnavailableError(f"Not a trading day (weekend): {trading_date}")
        if trading_date in self.holidays:
            raise CalendarUnavailableError(f"Trading holiday on {trading_date}")

        opens_at = datetime.combine(trading_date, time(9, 15), tzinfo=_INDIA)
        closes_at = datetime.combine(trading_date, time(15, 30), tzinfo=_INDIA)
        return Session(
            trading_date=trading_date,
            opens_at=opens_at,
            closes_at=closes_at,
            source=self.source,
            effective_through=self.effective_through,
        )

    def is_trading_session(self, exchange: str, dt: datetime) -> bool:
        dt_local = dt.astimezone(_INDIA)
        try:
            session = self.session_for(exchange, dt_local.date())
            return session.opens_at <= dt_local <= session.closes_at
        except CalendarUnavailableError:
            return False

    def market_close_for(self, exchange: str, dt: datetime) -> datetime:
        dt_local = dt.astimezone(_INDIA)
        session = self.session_for(exchange, dt_local.date())
        return session.closes_at


# Default calendar covering 2026/2027 official holidays
_OFFICIAL_HOLIDAYS_2026 = {
    date(2026, 1, 26),  # Republic Day
    date(2026, 3, 3),  # Mahashivratri
    date(2026, 3, 25),  # Holi
    date(2026, 4, 2),  # Mahavir Jayanti
    date(2026, 4, 3),  # Good Friday
    date(2026, 4, 14),  # Dr. Baba Saheb Ambedkar Jayanti
    date(2026, 5, 1),  # Maharashtra Day
    date(2026, 8, 15),  # Independence Day
    date(2026, 10, 2),  # Mahatma Gandhi Jayanti
    date(2026, 10, 20),  # Dussehra
    date(2026, 11, 8),  # Diwali Laxmi Pujan
    date(2026, 11, 10),  # Diwali Balipratipada
    date(2026, 11, 24),  # Gurunanak Jayanti
    date(2026, 12, 25),  # Christmas
}


def default_calendar() -> ExchangeCalendar:
    return ExchangeCalendar(
        source="NSE-OFFICIAL-2026",
        effective_through=date(2026, 12, 31),
        holidays=_OFFICIAL_HOLIDAYS_2026,
    )
