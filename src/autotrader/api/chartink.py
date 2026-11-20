"""Authenticated, durable ChartInk webhook intake."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from autotrader.core.database import get_db
from autotrader.core.models import OutboxEvent, Scanner, SignalInbox
from autotrader.core.security import digest_secret
from autotrader.integrations.chartink import map_payload

router = APIRouter(prefix="/hooks/chartink", tags=["ChartInk"])


@router.post("/{scanner_secret}", status_code=status.HTTP_202_ACCEPTED)
async def receive_chartink(
    scanner_secret: str,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Authenticate the configured scanner, persist signals, then acknowledge."""
    scanner = db.scalar(
        select(Scanner).where(Scanner.secret_digest == digest_secret(scanner_secret))
    )
    if scanner is None or not scanner.enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown scanner")
    if scanner.exchange not in {"NSE", "BSE"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unsupported exchange"
        )
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Expected a JSON alert"
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Expected a JSON object"
        )

    try:
        candidates = map_payload(scanner, payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    accepted: list[str] = []
    duplicates: list[str] = []
    for candidate in candidates:
        record = SignalInbox(
            scanner_id=scanner.id,
            trading_day=candidate.trading_day,
            identity_digest=candidate.identity_digest,
            symbol=candidate.symbol,
            raw_payload=candidate.source,
            status="ACCEPTED",
        )
        try:
            with db.begin_nested():
                db.add(record)
                db.flush()
        except IntegrityError:
            existing_id = db.scalar(
                select(SignalInbox.id).where(
                    SignalInbox.scanner_id == scanner.id,
                    SignalInbox.trading_day == candidate.trading_day,
                    SignalInbox.identity_digest == candidate.identity_digest,
                )
            )
            if existing_id is not None:
                duplicates.append(candidate.symbol)
                continue
            raise
        db.add(
            OutboxEvent(
                topic="signal.received",
                payload={"signal_id": str(record.id), "scanner_id": str(scanner.id)},
            )
        )
        accepted.append(candidate.symbol)
        db.commit()

    return {"accepted": accepted, "duplicates": duplicates}
