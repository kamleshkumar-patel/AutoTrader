"""Meta webhook verification and approval callback endpoint."""

import hmac
import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from autotrader.core.approvals import ApprovalError, decide
from autotrader.core.database import get_db
from autotrader.integrations.whatsapp import parse_button_decision, verify_signature

router = APIRouter(prefix="/hooks/whatsapp", tags=["WhatsApp"])


@router.get("")
async def verify_subscription(
    request: Request,
    mode: str = Query(alias="hub.mode"),
    verify_token: str = Query(alias="hub.verify_token"),
    challenge: str = Query(alias="hub.challenge"),
) -> Response:
    settings = request.app.state.settings
    expected = settings.whatsapp_verify_token
    if (
        mode != "subscribe"
        or expected is None
        or not hmac.compare_digest(verify_token, expected.get_secret_value())
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Webhook verification failed"
        )
    return Response(content=challenge, media_type="text/plain")


@router.post("")
async def receive_decision(request: Request, db: Session = Depends(get_db)) -> dict[str, str]:
    settings = request.app.state.settings
    app_secret = settings.whatsapp_app_secret
    raw_body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256")
    if app_secret is None or not verify_signature(
        raw_body, signature, app_secret.get_secret_value()
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Invalid webhook signature"
        )
    try:
        payload = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON callback"
        ) from exc
    parsed = parse_button_decision(payload)
    if parsed is None:
        return {"status": "received"}
    approval_text, decision, sender, message_id = parsed
    expected_sender = settings.whatsapp_approver_phone
    sender_digits = sender.removeprefix("+")
    expected_digits = expected_sender.removeprefix("+") if expected_sender else ""
    if not expected_digits or not hmac.compare_digest(sender_digits, expected_digits):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unexpected approver")
    try:
        approval_id = UUID(approval_text)
        decide(db, approval_id, message_id, sender, decision == "approve")
    except (ValueError, ApprovalError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Approval is no longer actionable"
        ) from exc
    return {"status": "processed"}
