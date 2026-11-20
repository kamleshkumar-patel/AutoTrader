"""Bounded order execution with fail-closed safety interlocks."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from autotrader.core.config import Settings
from autotrader.core.market_calendar import TradingCalendar, default_calendar
from autotrader.core.models import (
    AuditEvent,
    BrokerOrder,
    BrokerState,
    ProposedOrder,
    RunMode,
    TradeAction,
)
from autotrader.core.reconciliation import reconcile_by_tag, release_exit_reservation
from autotrader.integrations.kite import (
    KiteAdapter,
    is_depository_authorization_error,
)


class ExecutionError(ValueError):
    """Execution rejected due to failed safety preconditions."""


def execute_order(
    db: Session,
    order_id: UUID,
    settings: Settings,
    calendar: TradingCalendar | None = None,
    kite: Any | None = None,
) -> BrokerOrder:
    """Execute a proposed order with strict pre-conditions, dry-run simulation, and broker tag tracking."""
    order = db.scalar(select(ProposedOrder).where(ProposedOrder.id == order_id).with_for_update())
    if order is None:
        raise ExecutionError(f"Proposed order {order_id} not found")

    tag = KiteAdapter.broker_tag(order.id)
    existing_broker_order = db.scalar(
        select(BrokerOrder).where(BrokerOrder.proposed_order_id == order.id)
    )
    if existing_broker_order is not None and existing_broker_order.state in {
        BrokerState.COMPLETE,
        BrokerState.SUBMITTED,
        BrokerState.OPEN,
        BrokerState.PARTIAL,
    }:
        return existing_broker_order

    # 1. Interlock: Global emergency pause
    if settings.global_pause:
        broker_order = _record_blocked(
            db, order, tag, existing_broker_order, "Blocked: global pause is active"
        )
        db.add(
            AuditEvent(
                actor="system",
                event_type="order.blocked_by_pause",
                object_type="order",
                object_id=str(order.id),
                details={"symbol": order.symbol, "reason": "global_pause"},
            )
        )
        db.commit()
        return broker_order

    # 2. Interlock: Exchange trading session
    cal = calendar or default_calendar()
    now_utc = datetime.now(UTC)
    if not cal.is_trading_session(order.exchange, now_utc):
        broker_order = _record_blocked(
            db, order, tag, existing_broker_order, "Blocked: outside exchange trading session"
        )
        db.add(
            AuditEvent(
                actor="system",
                event_type="order.blocked_by_calendar",
                object_type="order",
                object_id=str(order.id),
                details={"symbol": order.symbol, "exchange": order.exchange},
            )
        )
        db.commit()
        return broker_order

    # 3. Dry-run Mode
    if order.mode is RunMode.DRY_RUN:
        sim_id = f"SIM-{order.id.hex[:12].upper()}"
        if existing_broker_order is None:
            existing_broker_order = BrokerOrder(
                proposed_order_id=order.id,
                broker_order_id=sim_id,
                broker_tag=tag,
                state=BrokerState.COMPLETE,
                filled_quantity=order.quantity,
                pending_quantity=0,
                status_message="Dry-run simulated fill",
            )
            db.add(existing_broker_order)
        else:
            existing_broker_order.broker_order_id = sim_id
            existing_broker_order.state = BrokerState.COMPLETE
            existing_broker_order.filled_quantity = order.quantity
            existing_broker_order.pending_quantity = 0
            existing_broker_order.status_message = "Dry-run simulated fill"

        db.add(
            AuditEvent(
                actor="system",
                event_type="order.simulated",
                object_type="order",
                object_id=str(order.id),
                details={
                    "symbol": order.symbol,
                    "quantity": order.quantity,
                    "price": str(order.limit_price),
                    "action": order.action.value,
                },
            )
        )
        if order.action in {TradeAction.SELL, TradeAction.PPB}:
            release_exit_reservation(db, order.id)
        db.commit()
        return existing_broker_order

    # 4. Live Mode prerequisites
    if not settings.live_enabled:
        broker_order = _record_blocked(
            db, order, tag, existing_broker_order, "Blocked: live execution is disabled"
        )
        db.commit()
        return broker_order

    adapter = kite or KiteAdapter(settings, db)

    # 5. Re-check exit positions prior to broker placement
    if order.action in {TradeAction.SELL, TradeAction.PPB}:
        try:
            snapshot = adapter.position_snapshot(order.exchange, order.symbol)
            available = snapshot.available_long_quantity()
            if available < order.quantity:
                broker_order = _record_blocked(
                    db,
                    order,
                    tag,
                    existing_broker_order,
                    f"Blocked: available quantity ({available}) no longer covers order ({order.quantity})",
                )
                release_exit_reservation(db, order.id)
                db.commit()
                return broker_order
        except Exception as exc:
            broker_order = _record_blocked(
                db, order, tag, existing_broker_order, f"Blocked: portfolio check failed: {exc}"
            )
            db.commit()
            return broker_order

    # 6. Execute order on Kite
    try:
        broker_order_id = adapter.place_limit_order(order)
        if existing_broker_order is None:
            existing_broker_order = BrokerOrder(
                proposed_order_id=order.id,
                broker_order_id=str(broker_order_id),
                broker_tag=tag,
                state=BrokerState.SUBMITTED,
                filled_quantity=0,
                pending_quantity=order.quantity,
                status_message="Submitted to Zerodha",
            )
            db.add(existing_broker_order)
        else:
            existing_broker_order.broker_order_id = str(broker_order_id)
            existing_broker_order.state = BrokerState.SUBMITTED
            existing_broker_order.filled_quantity = 0
            existing_broker_order.pending_quantity = order.quantity
            existing_broker_order.status_message = "Submitted to Zerodha"

        db.add(
            AuditEvent(
                actor="worker",
                event_type="order.submitted",
                object_type="broker_order",
                object_id=str(broker_order_id),
                details={"symbol": order.symbol, "quantity": order.quantity, "tag": tag},
            )
        )
        db.commit()
        return existing_broker_order

    except Exception as exc:
        if is_depository_authorization_error(exc):
            broker_order = _record_blocked(
                db,
                order,
                tag,
                existing_broker_order,
                "Depository authorization required (complete CDSL TPIN authorization on Kite)",
            )
            db.add(
                AuditEvent(
                    actor="worker",
                    event_type="order.depository_auth_required",
                    object_type="order",
                    object_id=str(order.id),
                    details={"symbol": order.symbol},
                )
            )
            db.commit()
            return broker_order

        # Handle timeout / ambiguity: reconcile by tag before assuming failure
        reconciled = reconcile_by_tag(adapter, db, order)
        if reconciled is not None:
            return reconciled

        # Otherwise record rejection
        msg = f"Order rejected by broker: {exc}"
        if existing_broker_order is None:
            existing_broker_order = BrokerOrder(
                proposed_order_id=order.id,
                broker_order_id=None,
                broker_tag=tag,
                state=BrokerState.REJECTED,
                filled_quantity=0,
                pending_quantity=order.quantity,
                status_message=msg,
            )
            db.add(existing_broker_order)
        else:
            existing_broker_order.state = BrokerState.REJECTED
            existing_broker_order.status_message = msg

        if order.action in {TradeAction.SELL, TradeAction.PPB}:
            release_exit_reservation(db, order.id)

        db.add(
            AuditEvent(
                actor="worker",
                event_type="order.rejected",
                object_type="order",
                object_id=str(order.id),
                details={"reason": str(exc)},
            )
        )
        db.commit()
        return existing_broker_order


def _record_blocked(
    db: Session,
    order: ProposedOrder,
    tag: str,
    existing: BrokerOrder | None,
    message: str,
) -> BrokerOrder:
    if existing is None:
        existing = BrokerOrder(
            proposed_order_id=order.id,
            broker_order_id=None,
            broker_tag=tag,
            state=BrokerState.BLOCKED,
            filled_quantity=0,
            pending_quantity=order.quantity,
            status_message=message,
        )
        db.add(existing)
    else:
        existing.state = BrokerState.BLOCKED
        existing.status_message = message
    return existing
