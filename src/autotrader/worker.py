"""Asynchronous outbox worker processing signals, WhatsApp approvals, and order execution."""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from autotrader.core.approvals import enqueue_approval
from autotrader.core.config import Settings, get_settings
from autotrader.core.database import SessionLocal
from autotrader.core.execution import execute_order
from autotrader.core.market_calendar import TradingCalendar, default_calendar
from autotrader.core.models import (
    ApprovalRequest,
    AuditEvent,
    ExitReservation,
    OutboxEvent,
    ProposedOrder,
    RunMode,
    Scanner,
    SignalInbox,
    TradeAction,
)
from autotrader.core.order_policy import OrderPolicyError, prepare_order
from autotrader.integrations.kite import KiteAdapter
from autotrader.integrations.whatsapp import send_approval

logger = logging.getLogger(__name__)


def process_signal_received(
    db: Session,
    payload: dict[str, Any],
    settings: Settings,
    calendar: TradingCalendar,
    kite: Any | None = None,
) -> ProposedOrder | None:
    """Turn an accepted inbox signal into an order candidate and enqueue approval or execution."""
    signal_id_str = payload.get("signal_id")
    if not signal_id_str:
        return None
    signal = db.get(SignalInbox, UUID(signal_id_str))
    if signal is None:
        return None

    scanner = db.get(Scanner, signal.scanner_id)
    if scanner is None or not scanner.enabled:
        return None

    adapter = kite or KiteAdapter(settings, db)
    try:
        quote = adapter.quote(scanner.exchange, signal.symbol)
    except Exception as exc:
        signal.status = "REJECTED"
        signal.rejection_reason = f"Quote failed: {exc}"
        db.commit()
        return None

    position = None
    if scanner.action in {TradeAction.SELL, TradeAction.PPB}:
        try:
            position = adapter.position_snapshot(scanner.exchange, signal.symbol)
        except Exception as exc:
            signal.status = "REJECTED"
            signal.rejection_reason = f"Position snapshot failed: {exc}"
            db.commit()
            return None

    mode = RunMode.LIVE if (settings.live_enabled and scanner.live_validated) else RunMode.DRY_RUN

    try:
        terms = prepare_order(scanner, signal.symbol, quote, position, mode=mode)
    except OrderPolicyError as exc:
        signal.status = "REJECTED"
        signal.rejection_reason = str(exc)
        db.commit()
        return None

    proposed = ProposedOrder(
        signal_id=signal.id,
        symbol=terms.symbol,
        exchange=terms.exchange,
        action=terms.action,
        quantity=terms.quantity,
        limit_price=terms.limit_price,
        product=terms.product,
        order_type=terms.order_type,
        validity=terms.validity,
        mode=terms.mode,
    )
    db.add(proposed)
    db.flush()

    if terms.action in {TradeAction.SELL, TradeAction.PPB}:
        reservation = ExitReservation(
            proposed_order_id=proposed.id,
            exchange=terms.exchange,
            symbol=terms.symbol,
            reserved_quantity=terms.quantity,
        )
        db.add(reservation)
        db.flush()

    # Determine approval requirement
    if settings.approval_bypass_enabled:
        db.add(
            AuditEvent(
                actor="system",
                event_type="approval.bypassed",
                object_type="order",
                object_id=str(proposed.id),
                details={"symbol": terms.symbol, "mode": terms.mode.value},
            )
        )
        if terms.mode is RunMode.DRY_RUN:
            db.add(OutboxEvent(topic="order.simulated", payload={"order_id": str(proposed.id)}))
        else:
            db.add(OutboxEvent(topic="order.approved", payload={"order_id": str(proposed.id)}))
    else:
        close_at = calendar.market_close_for(terms.exchange, datetime.now(UTC))
        enqueue_approval(db, proposed, close_at)

    signal.status = "PROCESSED"
    db.commit()
    return proposed


async def process_whatsapp_requested(
    db: Session,
    payload: dict[str, Any],
    settings: Settings,
) -> None:
    """Send Meta WhatsApp interactive template message."""
    approval_id_str = payload.get("approval_id")
    order_id_str = payload.get("order_id")
    if not approval_id_str or not order_id_str:
        return

    approval = db.get(ApprovalRequest, UUID(approval_id_str))
    order = db.get(ProposedOrder, UUID(order_id_str))
    if approval is None or order is None:
        return

    expires_iso = approval.expires_at.isoformat()
    try:
        msg_id = await send_approval(settings, order, str(approval.id), expires_iso)
        approval.provider_message_id = msg_id
        db.commit()
    except Exception as exc:
        logger.error("Failed to send WhatsApp message for approval %s: %s", approval.id, exc)


def process_outbox_item(
    db: Session,
    item: OutboxEvent,
    settings: Settings,
    calendar: TradingCalendar,
    kite: Any | None = None,
) -> None:
    """Process a single synchronous outbox item."""
    if item.topic == "signal.received":
        process_signal_received(db, item.payload, settings, calendar, kite)
    elif item.topic in {"order.approved", "order.simulated"}:
        order_id_str = item.payload.get("order_id")
        if order_id_str:
            execute_order(db, UUID(order_id_str), settings, calendar=calendar, kite=kite)
    elif item.topic == "broker.order.updated":
        pass


async def run_worker_cycle(
    settings: Settings | None = None,
    calendar: TradingCalendar | None = None,
    kite: Any | None = None,
) -> int:
    """Run one pass over uncompleted outbox tasks. Returns number of tasks processed."""
    config = settings or get_settings()
    cal = calendar or default_calendar()
    processed = 0

    with SessionLocal() as db:
        items = db.scalars(
            select(OutboxEvent)
            .where(OutboxEvent.processed_at.is_(None))
            .order_by(OutboxEvent.created_at)
            .limit(50)
        ).all()

        for item in items:
            try:
                if item.topic == "whatsapp.approval.requested":
                    await process_whatsapp_requested(db, item.payload, config)
                else:
                    process_outbox_item(db, item, config, cal, kite)
                item.processed_at = datetime.now(UTC)
                db.commit()
                processed += 1
            except Exception as exc:
                item.attempt_count += 1
                logger.exception("Error processing outbox item %s: %s", item.id, exc)
                db.commit()

    return processed


async def worker_loop(poll_interval: float = 1.0) -> None:
    """Continuous worker daemon loop."""
    logger.info("AutoTrader background outbox worker started")
    settings = get_settings()
    calendar = default_calendar()

    while True:
        try:
            await run_worker_cycle(settings=settings, calendar=calendar)
        except Exception as exc:
            logger.exception("Worker cycle error: %s", exc)
        await asyncio.sleep(poll_interval)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(worker_loop())
