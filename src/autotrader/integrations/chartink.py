"""ChartInk payload field extraction and per-symbol identity construction."""

from typing import Any

from autotrader.core.models import Scanner
from autotrader.core.signals import (
    SignalCandidate,
    SignalValidationError,
    normalize_symbol,
    read_field,
    stable_digest,
    trading_day,
)


def payload_rows(payload: dict[str, Any], symbol_field: str) -> list[dict[str, Any]]:
    """Return signal rows from a one-symbol or multi-symbol alert."""
    stocks = payload.get("stocks")
    if isinstance(stocks, list):
        rows = [row for row in stocks if isinstance(row, dict)]
        if rows:
            return rows
    symbols = payload.get("symbols")
    if isinstance(symbols, list):
        rows = [row if isinstance(row, dict) else {symbol_field: row} for row in symbols]
        if rows:
            return rows
    return [payload]


def map_payload(scanner: Scanner, payload: dict[str, Any]) -> list[SignalCandidate]:
    candidates: list[SignalCandidate] = []
    rows = payload_rows(payload, scanner.symbol_field)
    for row in rows:
        value = read_field(row, scanner.symbol_field)
        if value is None and row is not payload:
            value = read_field(payload, scanner.symbol_field)
        symbol = normalize_symbol(value)
        identity_values: dict[str, Any] = {}
        for field in scanner.identity_fields:
            item = read_field(row, field)
            if item is None and row is not payload:
                item = read_field(payload, field)
            if item is None:
                raise SignalValidationError(f"configured identity field is missing: {field}")
            identity_values[field] = item
        if not identity_values:
            # The full normalized row falls back to exact-payload deduplication.
            identity_values = {"payload": row}
        candidates.append(
            SignalCandidate(
                symbol=symbol,
                action=scanner.action,
                identity_digest=stable_digest(
                    str(scanner.id), symbol, scanner.action, identity_values
                ),
                trading_day=trading_day(),
                source=row,
            )
        )
    if not candidates:
        raise SignalValidationError("alert contains no symbol rows")
    return candidates
