"""Authenticated broker order updates from Kite Connect."""

import hashlib
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from autotrader.core.config import Settings
from autotrader.core.database import SessionLocal
from autotrader.core.models import BrokerOrder, BrokerState, BrokerStatusEvent, OutboxEvent
from autotrader.integrations.kite import map_broker_state, verify_postback

router = APIRouter(prefix="/hooks/kite", tags=["Zerodha"])


def _apply_update(db: Session, settings: Settings, payload: dict[str, Any]) -> str:
    order_id = payload.get("order_id")
    if not isinstance(order_id, str):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed broker update"
        )
    broker_order = db.scalar(
        select(BrokerOrder).where(BrokerOrder.broker_order_id == order_id).with_for_update()
    )
    if broker_order is None:
        return "unmatched"
    tag = payload.get("tag")
    if tag != broker_order.broker_tag or not str(tag).startswith("AT"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Broker order tag mismatch"
        )
    quantity = payload.get("quantity")
    filled = payload.get("filled_quantity")
    state_text = payload.get("status")
    if (
        not isinstance(quantity, int)
        or not isinstance(filled, int)
        or not isinstance(state_text, str)
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed broker update"
        )
    new_state = map_broker_state(state_text, filled, quantity)
    if broker_order.state in {BrokerState.COMPLETE, BrokerState.REJECTED, BrokerState.CANCELLED}:
        return "duplicate"
    if filled < broker_order.filled_quantity or filled > quantity:
        return "stale"
    event_seed = "|".join(
        str(payload.get(field, ""))
        for field in (
            "order_id",
            "order_timestamp",
            "status",
            "filled_quantity",
            "pending_quantity",
            "cancelled_quantity",
        )
    )
    identity = hashlib.sha256(event_seed.encode("utf-8")).hexdigest()
    if db.scalar(
        select(BrokerStatusEvent.id).where(
            BrokerStatusEvent.broker_order_id == broker_order.id,
            BrokerStatusEvent.identity_digest == identity,
        )
    ):
        return "duplicate"
    db.add(
        BrokerStatusEvent(
            broker_order_id=broker_order.id,
            identity_digest=identity,
            status=state_text,
            filled_quantity=filled,
        )
    )
    db.flush()
    broker_order.state = new_state
    broker_order.filled_quantity = filled
    broker_order.pending_quantity = max(
        0, quantity - filled - int(payload.get("cancelled_quantity", 0) or 0)
    )
    broker_order.status_message = (
        payload.get("status_message") if isinstance(payload.get("status_message"), str) else None
    )
    db.add(
        OutboxEvent(topic="broker.order.updated", payload={"broker_order_id": str(broker_order.id)})
    )
    db.commit()
    return "updated"


@router.post("/postback")
async def receive_postback(request: Request) -> dict[str, str]:
    settings: Settings = request.app.state.settings
    secret = settings.kite_api_secret
    raw_body = await request.body()
    try:
        payload = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid broker update"
        ) from exc
    if (
        secret is None
        or not isinstance(payload, dict)
        or not verify_postback(payload, secret.get_secret_value())
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid broker checksum")
    if payload.get("user_id") != settings.configured_zerodha_user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Broker account mismatch")
    with SessionLocal() as db:
        result = _apply_update(db, settings, payload)
    return {"status": result}
