"""Daily owner-driven Kite login and account-bound callback handling."""

from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from autotrader.core.config import Settings
from autotrader.core.database import get_db
from autotrader.core.models import AuditEvent, BrokerCredential
from autotrader.core.security import (
    decrypt_secret,
    encrypt_secret,
    new_one_time_token,
    require_operator,
    verify_csrf,
)

router = APIRouter(prefix="/admin/kite", tags=["Zerodha"])
_INDIA = ZoneInfo("Asia/Kolkata")


def _client(settings: Settings) -> Any:
    if not settings.kite_api_key:
        raise HTTPException(status_code=503, detail="Kite API key is not configured")
    from kiteconnect import KiteConnect

    return KiteConnect(api_key=settings.kite_api_key)


def _next_expiry(now: datetime) -> datetime:
    local = now.astimezone(_INDIA)
    next_day = local.date() + timedelta(days=1)
    return datetime.combine(next_day, time(hour=6), tzinfo=_INDIA).astimezone(UTC)


@router.post("/login")
async def start_login(
    request: Request,
    _: str = Depends(require_operator),
    csrf_token: str = Header(alias="X-CSRF-Token"),
) -> dict[str, str]:
    verify_csrf(request, csrf_token)
    settings: Settings = request.app.state.settings
    if not settings.kite_api_key or settings.kite_api_secret is None:
        raise HTTPException(status_code=503, detail="Kite Connect credentials are not configured")
    # Kite's login redirect does not return an OAuth state parameter; the signed,
    # same-browser owner session carries this one-time nonce to the callback.
    request.session["kite_login_nonce"] = new_one_time_token()
    request.session["kite_login_nonce_issued"] = datetime.now(UTC).timestamp()
    client = _client(settings)
    return {"login_url": client.login_url()}


@router.get("/callback")
async def complete_login(
    request: Request,
    request_token: str,
    db: Session = Depends(get_db),
    _: str = Depends(require_operator),
) -> Response:
    settings: Settings = request.app.state.settings
    expected_user = settings.configured_zerodha_user_id
    api_secret = settings.kite_api_secret
    nonce = request.session.pop("kite_login_nonce", None)
    issued = request.session.pop("kite_login_nonce_issued", None)
    request.session.pop("csrf_token", None)
    if (
        not isinstance(nonce, str)
        or not isinstance(issued, (int, float))
        or datetime.now(UTC).timestamp() - issued > 300
        or expected_user is None
        or api_secret is None
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Kite login session is missing or expired"
        )
    try:
        data = await run_in_threadpool(
            _client(settings).generate_session, request_token, api_secret.get_secret_value()
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="Kite login exchange failed"
        ) from exc
    user_id = data.get("user_id")
    access_token = data.get("access_token")
    if (
        not isinstance(user_id, str)
        or user_id != expected_user
        or not isinstance(access_token, str)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Kite account does not match configuration",
        )
    credential = db.get(BrokerCredential, 1)
    values = {
        "id": 1,
        "kite_user_id": user_id,
        "encrypted_access_token": encrypt_secret(access_token, settings),
        "expires_at": _next_expiry(datetime.now(UTC)),
    }
    if credential is None:
        db.add(BrokerCredential(**values))
    else:
        for name, value in values.items():
            setattr(credential, name, value)
    db.add(
        AuditEvent(actor="owner", event_type="kite.session.created", object_type="broker_session")
    )
    db.commit()
    redirect = RedirectResponse(url="/admin?kite=connected", status_code=status.HTTP_303_SEE_OTHER)
    redirect.headers["Cache-Control"] = "no-store"
    return redirect


@router.delete("/session")
async def clear_session(
    request: Request,
    _: str = Depends(require_operator),
    csrf_token: str = Header(alias="X-CSRF-Token"),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    verify_csrf(request, csrf_token)
    credential = db.get(BrokerCredential, 1)
    if credential is not None:
        db.delete(credential)
        db.add(
            AuditEvent(
                actor="owner", event_type="kite.session.revoked", object_type="broker_session"
            )
        )
        db.commit()
    return {"status": "disconnected"}


def active_access_token(db: Session, settings: Settings) -> str:
    credential = db.get(BrokerCredential, 1)
    if credential is None:
        raise RuntimeError("Kite session is missing or expired")
    expiry = credential.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    if expiry <= datetime.now(UTC):
        raise RuntimeError("Kite session is missing or expired")
    if credential.kite_user_id != settings.configured_zerodha_user_id:
        raise RuntimeError("Kite session account does not match configuration")
    return decrypt_secret(credential.encrypted_access_token, settings)
