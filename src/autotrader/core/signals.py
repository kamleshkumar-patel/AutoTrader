"""ChartInk payload normalization and signal identity helpers."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from autotrader.core.models import TradeAction

_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9&._-]{0,29}$")
_INDIA = ZoneInfo("Asia/Kolkata")


class SignalValidationError(ValueError):
    """A payload cannot be mapped to a safe signal."""


@dataclass(frozen=True, slots=True)
class SignalCandidate:
    symbol: str
    action: TradeAction
    identity_digest: str
    trading_day: str
    source: dict[str, Any]


def trading_day(now: datetime | None = None) -> str:
    current = now or datetime.now(UTC)
    return current.astimezone(_INDIA).date().isoformat()


def read_field(payload: dict[str, Any], path: str) -> Any:
    value: Any = payload
    for segment in path.split("."):
        if isinstance(value, dict):
            value = value.get(segment)
        else:
            return None
    return value


def normalize_symbol(value: Any) -> str:
    if not isinstance(value, str):
        raise SignalValidationError("symbol must be text")
    symbol = value.strip().upper()
    if not _SYMBOL_PATTERN.fullmatch(symbol):
        raise SignalValidationError("symbol has an unsupported format")
    return symbol


def stable_digest(scanner_id: str, symbol: str, action: TradeAction, fields: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"scanner": scanner_id, "symbol": symbol, "action": action.value, "identity": fields},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

