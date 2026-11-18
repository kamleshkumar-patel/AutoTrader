"""Exchange-qualified cash-equity instrument resolution."""

from dataclasses import dataclass

from autotrader.core.signals import SignalValidationError, normalize_symbol


@dataclass(frozen=True, slots=True)
class CashInstrument:
    exchange: str
    symbol: str
    instrument_token: int


class InstrumentCatalog:
    """Reject missing and ambiguous symbols instead of guessing an exchange."""

    def __init__(self, instruments: list[CashInstrument]) -> None:
        self._by_key: dict[tuple[str, str], CashInstrument] = {}
        for instrument in instruments:
            key = (instrument.exchange.upper(), normalize_symbol(instrument.symbol))
            if key in self._by_key:
                raise SignalValidationError(f"ambiguous instrument mapping for {key[0]}:{key[1]}")
            self._by_key[key] = instrument

    def resolve(self, exchange: str, symbol: str) -> CashInstrument:
        key = (exchange.upper(), normalize_symbol(symbol))
        if key[0] not in {"NSE", "BSE"}:
            raise SignalValidationError("only NSE and BSE cash instruments are supported")
        try:
            return self._by_key[key]
        except KeyError as exc:
            raise SignalValidationError(f"unknown cash instrument {key[0]}:{key[1]}") from exc

