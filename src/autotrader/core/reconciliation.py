"""Truthful order book reconciliation and reservation release."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from autotrader.core.models import (
    AuditEvent,
    BrokerOrder,
    BrokerState,
    ExitReservation,
    ProposedOrder,
)
from autotrader.integrations.kite import KiteAdapter, map_broker_state


def release_exit_reservation(db: Session, proposed_order_id: UUID) -> None:
    """Release any unreleased exit reservation once an exit order is terminal or cancelled."""
    reservation = db.scalar(
        select(ExitReservation).where(
            ExitReservation.proposed_order_id == proposed_order_id,
            ExitReservation.released_at.is_(None),
        )
    )
    if reservation is not None:
        reservation.released_at = datetime.now(UTC)
        db.add(
            AuditEvent(
                actor="reconciliation",
                event_type="reservation.released",
                object_type="exit_reservation",
                object_id=str(reservation.id),
                details={"symbol": reservation.symbol, "quantity": reservation.reserved_quantity},
            )
        )


def reconcile_by_tag(kite_adapter: Any, db: Session, order: ProposedOrder) -> BrokerOrder | None:
    """Find an order in the broker order book by its deterministic tag."""
    tag = KiteAdapter.broker_tag(order.id)
    try:
        broker_orders = kite_adapter._client.orders()
    except Exception:
        return None

    matching: list[dict[str, Any]] = [
        o for o in broker_orders if isinstance(o, dict) and o.get("tag") == tag
    ]
    if not matching:
        return None

    record = matching[0]
    broker_id = str(record.get("order_id", ""))
    status_str = str(record.get("status", "UNKNOWN"))
    ordered_qty = int(record.get("quantity", order.quantity))
    filled_qty = int(record.get("filled_quantity", 0))

    state = map_broker_state(status_str, filled_qty, ordered_qty)
    existing = db.scalar(select(BrokerOrder).where(BrokerOrder.proposed_order_id == order.id))
    if existing is None:
        existing = BrokerOrder(
            proposed_order_id=order.id,
            broker_order_id=broker_id,
            broker_tag=tag,
            state=state,
            filled_quantity=filled_qty,
            pending_quantity=max(0, ordered_qty - filled_qty),
            status_message=record.get("status_message"),
        )
        db.add(existing)
    else:
        existing.broker_order_id = broker_id
        existing.state = state
        existing.filled_quantity = filled_qty
        existing.pending_quantity = max(0, ordered_qty - filled_qty)
        existing.status_message = record.get("status_message")

    if state in {BrokerState.COMPLETE, BrokerState.REJECTED, BrokerState.CANCELLED}:
        release_exit_reservation(db, order.id)

    db.commit()
    return existing


def reconcile_open_orders(kite_adapter: Any, db: Session) -> list[BrokerOrder]:
    """Reconcile all tracked open and submitted orders against Kite's order book."""
    terminal = {BrokerState.COMPLETE, BrokerState.REJECTED, BrokerState.CANCELLED}
    open_orders = db.scalars(select(BrokerOrder).where(BrokerOrder.state.not_in(terminal))).all()
    if not open_orders:
        return []

    try:
        broker_orders = {
            str(o.get("order_id")): o
            for o in kite_adapter._client.orders()
            if isinstance(o, dict) and o.get("order_id")
        }
    except Exception:
        return list(open_orders)

    updated: list[BrokerOrder] = []
    for order in open_orders:
        if not order.broker_order_id or order.broker_order_id not in broker_orders:
            continue
        data = broker_orders[order.broker_order_id]
        status_str = str(data.get("status", "UNKNOWN"))
        ordered_qty = int(data.get("quantity", order.pending_quantity + order.filled_quantity))
        filled_qty = int(data.get("filled_quantity", order.filled_quantity))

        new_state = map_broker_state(status_str, filled_qty, ordered_qty)
        order.state = new_state
        order.filled_quantity = filled_qty
        order.pending_quantity = max(0, ordered_qty - filled_qty)
        order.status_message = data.get("status_message")

        if new_state in terminal:
            release_exit_reservation(db, order.proposed_order_id)
        updated.append(order)

    db.commit()
    return updated
