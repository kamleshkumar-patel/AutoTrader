"""Deterministic CNC LIMIT order sizing and price policy."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_DOWN, ROUND_UP, Decimal

from autotrader.core.models import RunMode, Scanner, TradeAction
from autotrader.core.portfolio import PositionSnapshot


class OrderPolicyError(ValueError):
    """A signal cannot safely produce an order under current settings."""


@dataclass(frozen=True, slots=True)
class Quote:
    last_price: Decimal
    tick_size: Decimal
    lower_circuit: Decimal
    upper_circuit: Decimal
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class OrderTerms:
    exchange: str
    symbol: str
    action: TradeAction
    quantity: int
    limit_price: Decimal
    product: str = "CNC"
    order_type: str = "LIMIT"
    validity: str = "DAY"
    mode: RunMode = RunMode.DRY_RUN


def _round_to_tick(value: Decimal, tick: Decimal, rounding: str) -> Decimal:
    if tick <= 0:
        raise OrderPolicyError("instrument tick size is invalid")
    steps = (value / tick).to_integral_value(rounding=rounding)
    return steps * tick


def limit_price(action: TradeAction, quote: Quote, buffer_percent: Decimal) -> Decimal:
    now = datetime.now(UTC)
    observed = (
        quote.observed_at if quote.observed_at.tzinfo else quote.observed_at.replace(tzinfo=UTC)
    )
    if (now - observed.astimezone(UTC)).total_seconds() > 3 or observed > now:
        raise OrderPolicyError("quote is stale or has a future timestamp")
    if quote.last_price <= 0 or buffer_percent < 0 or buffer_percent >= 100:
        raise OrderPolicyError("quote or price buffer is invalid")
    if quote.lower_circuit <= 0 or quote.upper_circuit < quote.lower_circuit:
        raise OrderPolicyError("exchange price band is invalid")

    direction = Decimal(1) + buffer_percent / Decimal(100)
    if action is TradeAction.BUY:
        price = _round_to_tick(quote.last_price * direction, quote.tick_size, ROUND_UP)
    else:
        price = _round_to_tick(
            quote.last_price * (Decimal(1) - buffer_percent / Decimal(100)),
            quote.tick_size,
            ROUND_DOWN,
        )
    if price < quote.lower_circuit or price > quote.upper_circuit or price <= 0:
        raise OrderPolicyError("calculated limit is outside the exchange price band")
    return price


def prepare_order(
    scanner: Scanner,
    symbol: str,
    quote: Quote,
    position: PositionSnapshot | None,
    mode: RunMode,
) -> OrderTerms:
    if scanner.exchange not in {"NSE", "BSE"}:
        raise OrderPolicyError("only NSE and BSE cash equities are supported")
    price = limit_price(scanner.action, quote, scanner.price_buffer_percent)
    if scanner.action is TradeAction.BUY:
        budget = scanner.rupee_amount
        if budget is None or budget <= 0:
            raise OrderPolicyError("scanner rupee amount is missing or invalid")
        quantity = int((budget / price).to_integral_value(rounding=ROUND_DOWN))
        if quantity < 1 or Decimal(quantity) * price > budget:
            raise OrderPolicyError("configured budget cannot buy one share at the approved limit")
    else:
        if position is None or position.exchange != scanner.exchange or position.symbol != symbol:
            raise OrderPolicyError("matching broker position snapshot is required for an exit")
        try:
            available = position.available_long_quantity()
        except ValueError as exc:
            raise OrderPolicyError(str(exc)) from exc
        if available <= 0:
            raise OrderPolicyError("no available long quantity remains")
        if scanner.action is TradeAction.SELL:
            quantity = available
        else:
            percent = scanner.ppb_percent
            if percent is None or percent <= 0 or percent > 100:
                raise OrderPolicyError("PPB percentage is missing or outside (0, 100]")
            quantity = int(
                (Decimal(available) * percent / Decimal(100)).to_integral_value(rounding=ROUND_DOWN)
            )
            if quantity < 1:
                raise OrderPolicyError("PPB percentage rounds to zero shares")
    return OrderTerms(
        exchange=scanner.exchange,
        symbol=symbol,
        action=scanner.action,
        quantity=quantity,
        limit_price=price,
        mode=mode,
    )
