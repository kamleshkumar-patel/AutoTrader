"""Zerodha Kite Connect adapter with exact-term CNC LIMIT placement."""

import hashlib
import hmac
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from autotrader.core.config import Settings
from autotrader.core.models import (
    BrokerCredential,
    BrokerOrder,
    BrokerState,
    ExitReservation,
    ProposedOrder,
    TradeAction,
)
from autotrader.core.order_policy import OrderPolicyError, Quote
from autotrader.core.portfolio import PositionSnapshot
from autotrader.core.security import decrypt_secret


class KiteAdapter:
    def __init__(self, settings: Settings, db: Session) -> None:
        self.settings = settings
        self.db = db
        self._instruments: dict[str, list[dict[str, Any]]] = {}
        self._client = self._make_client()

    def _make_client(self) -> Any:
        credential = self.db.get(BrokerCredential, 1)
        if credential is None:
            raise RuntimeError("Kite session is missing or expired")
        expiry = credential.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        if expiry <= datetime.now(UTC):
            raise RuntimeError("Kite session is missing or expired")
        if credential.kite_user_id != self.settings.configured_zerodha_user_id:
            raise RuntimeError("Kite session account does not match configuration")
        if not self.settings.kite_api_key:
            raise RuntimeError("Kite API key is missing")
        from kiteconnect import KiteConnect

        client = KiteConnect(api_key=self.settings.kite_api_key)
        client.set_access_token(decrypt_secret(credential.encrypted_access_token, self.settings))
        return client

    def instrument(self, exchange: str, symbol: str) -> dict[str, Any]:
        if exchange not in self._instruments:
            self._instruments[exchange] = self._client.instruments(exchange)
        matches = [
            row
            for row in self._instruments[exchange]
            if row.get("tradingsymbol") == symbol
            and row.get("exchange") == exchange
            and row.get("instrument_type") == "EQ"
            and row.get("segment") == exchange
        ]
        if len(matches) != 1:
            raise OrderPolicyError("instrument is missing or ambiguous in the current Kite master")
        return matches[0]

    def quote(self, exchange: str, symbol: str) -> Quote:
        instrument = self.instrument(exchange, symbol)
        key = f"{exchange}:{symbol}"
        data = self._client.quote([key]).get(key)
        if not isinstance(data, dict):
            raise OrderPolicyError("Kite did not return a fresh quote")
        price = data.get("last_price")
        low = data.get("lower_circuit_limit")
        high = data.get("upper_circuit_limit")
        stamp = data.get("last_trade_time") or data.get("timestamp")
        if isinstance(stamp, str):
            try:
                stamp = datetime.fromisoformat(stamp)
            except ValueError:
                stamp = None
        if not all(
            isinstance(value, (int, float)) for value in (price, low, high)
        ) or not isinstance(stamp, datetime):
            raise OrderPolicyError("Kite quote is missing price, circuit, or timestamp data")
        return Quote(
            Decimal(str(price)),
            Decimal(str(instrument["tick_size"])),
            Decimal(str(low)),
            Decimal(str(high)),
            stamp,
        )

    def position_snapshot(self, exchange: str, symbol: str) -> PositionSnapshot:
        holdings = [
            item
            for item in self._client.holdings()
            if item.get("exchange") == exchange and item.get("tradingsymbol") == symbol
        ]
        if len(holdings) > 1:
            raise RuntimeError("multiple matching Kite holdings were returned")
        holding = holdings[0] if holdings else {}
        quantities = self._client.positions()
        day_positions = quantities.get("net") if isinstance(quantities, dict) else None
        if not isinstance(day_positions, list):
            raise RuntimeError("Kite positions response is incomplete")
        day = [
            item
            for item in day_positions
            if item.get("exchange") == exchange
            and item.get("tradingsymbol") == symbol
            and item.get("product") == "CNC"
        ]
        if len(day) > 1:
            raise RuntimeError("multiple matching CNC positions were returned")
        day_net = int(day[0].get("quantity", 0)) if day else 0
        open_remaining = self._open_sell_quantity(exchange, symbol)
        reserved = (
            self.db.scalar(
                select(func.coalesce(func.sum(ExitReservation.reserved_quantity), 0))
                .join(ProposedOrder, ExitReservation.proposed_order_id == ProposedOrder.id)
                .outerjoin(BrokerOrder, BrokerOrder.proposed_order_id == ProposedOrder.id)
                .where(
                    ExitReservation.exchange == exchange,
                    ExitReservation.symbol == symbol,
                    ExitReservation.released_at.is_(None),
                    BrokerOrder.broker_order_id.is_(None),
                )
            )
            or 0
        )
        mtf = holding.get("mtf", {}) if isinstance(holding, dict) else {}
        mtf_quantity = int(mtf.get("quantity", 0)) if isinstance(mtf, dict) else 0
        settled_quantity = int(holding.get("quantity", 0)) - mtf_quantity
        if settled_quantity < 0:
            raise RuntimeError("Kite holding quantity conflicts with MTF quantity")
        return PositionSnapshot(
            exchange=exchange,
            symbol=symbol,
            settled_quantity=settled_quantity,
            t1_quantity=int(holding.get("t1_quantity", 0)),
            holding_used_quantity=int(holding.get("used_quantity", 0)),
            cnc_day_net_quantity=day_net,
            open_sell_remaining=open_remaining,
            unsubmitted_exit_reservations=int(reserved),
            complete=True,
        )

    def _open_sell_quantity(self, exchange: str, symbol: str) -> int:
        terminal = {"COMPLETE", "CANCELLED", "REJECTED"}
        known_open = {
            "OPEN",
            "TRIGGER PENDING",
            "AMO REQ RECEIVED",
            "PUT ORDER REQ RECEIVED",
            "VALIDATION PENDING",
            "MODIFY VALIDATION PENDING",
            "CANCEL PENDING",
            "MODIFY PENDING",
        }
        total = 0
        for order in self._client.orders():
            if (
                order.get("exchange") != exchange
                or order.get("tradingsymbol") != symbol
                or order.get("transaction_type") != "SELL"
                or order.get("product") != "CNC"
            ):
                continue
            state = order.get("status")
            if state in terminal:
                continue
            if state not in known_open:
                raise RuntimeError(
                    "an unrecognized CNC sell order prevents safe quantity reconciliation"
                )
            total += max(
                0,
                int(order.get("quantity", 0))
                - int(order.get("filled_quantity", 0))
                - int(order.get("cancelled_quantity", 0)),
            )
        return total

    @staticmethod
    def broker_tag(proposed_order_id: UUID) -> str:
        digest = hashlib.sha256(proposed_order_id.bytes).hexdigest().upper()
        return "AT" + digest[:18]

    def place_limit_order(self, order: ProposedOrder) -> str:
        if order.product != "CNC" or order.order_type != "LIMIT" or order.validity != "DAY":
            raise ValueError("only approved CNC LIMIT DAY order terms are supported")
        return str(
            self._client.place_order(
                variety=self._client.VARIETY_REGULAR,
                exchange=order.exchange,
                tradingsymbol=order.symbol,
                transaction_type=self._client.TRANSACTION_TYPE_BUY
                if order.action is TradeAction.BUY
                else self._client.TRANSACTION_TYPE_SELL,
                quantity=order.quantity,
                product=self._client.PRODUCT_CNC,
                order_type=self._client.ORDER_TYPE_LIMIT,
                price=float(order.limit_price),
                validity=self._client.VALIDITY_DAY,
                tag=self.broker_tag(order.id),
            )
        )


def verify_postback(payload: dict[str, Any], api_secret: str) -> bool:
    order_id = payload.get("order_id")
    timestamp = payload.get("order_timestamp")
    checksum = payload.get("checksum")
    if not (isinstance(order_id, str) and isinstance(timestamp, str) and isinstance(checksum, str)):
        return False
    expected = hashlib.sha256((order_id + timestamp + api_secret).encode("utf-8")).hexdigest()
    return hmac.compare_digest(expected, checksum)


def map_broker_state(status: str, filled: int, ordered: int) -> BrokerState:
    if status == "COMPLETE" and filled >= ordered:
        return BrokerState.COMPLETE
    if status == "REJECTED":
        return BrokerState.REJECTED
    if status == "CANCELLED":
        return BrokerState.CANCELLED
    if status == "UPDATE":
        return BrokerState.PARTIAL if filled > 0 else BrokerState.OPEN
    if status in {"OPEN", "TRIGGER PENDING", "AMO REQ RECEIVED", "PUT ORDER REQ RECEIVED"}:
        return BrokerState.PARTIAL if filled > 0 else BrokerState.OPEN
    return BrokerState.UNKNOWN


def is_depository_authorization_error(error: Exception) -> bool:
    code = getattr(error, "code", None) or getattr(error, "status_code", None)
    message = str(error).lower()
    return code == 428 or (
        "authoris" in message and ("depository" in message or "quantity" in message)
    )
