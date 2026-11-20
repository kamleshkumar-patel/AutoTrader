"""Operator web dashboard, scanner configuration, and audit review."""

import secrets
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from autotrader.core.config import Settings
from autotrader.core.database import get_db
from autotrader.core.models import (
    AuditEvent,
    BrokerCredential,
    BrokerOrder,
    ProposedOrder,
    Scanner,
    SignalInbox,
    TradeAction,
)
from autotrader.core.security import (
    digest_secret,
    new_one_time_token,
    require_operator,
    verify_csrf,
)

templates_dir = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(templates_dir))

router = APIRouter(prefix="/admin", tags=["Dashboard"])


def _csrf(request: Request) -> str:
    token = request.session.get("csrf_token")
    if not isinstance(token, str):
        token = new_one_time_token()
        request.session["csrf_token"] = token
    return token


def _is_logged_in(request: Request) -> bool:
    return request.session.get("operator") == "owner"


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> Response:
    if _is_logged_in(request):
        return RedirectResponse(url="/admin", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(request, "login.html", {"error": None})


@router.post("/login", response_class=HTMLResponse)
async def handle_login(request: Request, password: str = Form(...)) -> Response:
    from autotrader.api.app import verify_password

    settings = request.app.state.settings
    if not verify_password(password, settings.owner_password_hash):
        return templates.TemplateResponse(
            request, "login.html", {"error": "Invalid master password"}, status_code=401
        )
    request.session.clear()
    request.session["operator"] = "owner"
    request.session["csrf_token"] = new_one_time_token()
    return RedirectResponse(url="/admin", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/logout")
async def logout(request: Request) -> Response:
    request.session.clear()
    return RedirectResponse(url="/admin/login", status_code=status.HTTP_303_SEE_OTHER)


@router.get("", response_class=HTMLResponse)
async def dashboard_home(
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    if not _is_logged_in(request):
        return RedirectResponse(url="/admin/login", status_code=status.HTTP_303_SEE_OTHER)

    settings: Settings = request.app.state.settings
    csrf_token = _csrf(request)

    credential = db.get(BrokerCredential, 1)
    kite_connected = False
    kite_user = None
    kite_expires = None
    if credential and credential.expires_at.replace(tzinfo=UTC) > datetime.now(UTC):
        kite_connected = True
        kite_user = credential.kite_user_id
        kite_expires = credential.expires_at.strftime("%Y-%m-%d %H:%M:%S")

    recent_orders_query = (
        select(ProposedOrder, BrokerOrder)
        .outerjoin(BrokerOrder, BrokerOrder.proposed_order_id == ProposedOrder.id)
        .order_by(desc(ProposedOrder.created_at))
        .limit(10)
    )
    order_rows = db.execute(recent_orders_query).all()
    recent_orders = [
        {
            "created_at": prop.created_at,
            "symbol": prop.symbol,
            "exchange": prop.exchange,
            "action": prop.action.value,
            "quantity": prop.quantity,
            "limit_price": prop.limit_price,
            "mode": prop.mode.value,
            "status": broker.state.value if broker else "PENDING",
        }
        for prop, broker in order_rows
    ]

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "csrf_token": csrf_token,
            "live_enabled": settings.live_enabled,
            "global_pause": settings.global_pause,
            "approval_bypass": settings.approval_bypass_enabled,
            "kite_connected": kite_connected,
            "kite_user_id": kite_user,
            "kite_expires_at": kite_expires,
            "recent_orders": recent_orders,
        },
    )


@router.get("/scanners", response_class=HTMLResponse)
async def scanners_page(
    request: Request,
    db: Session = Depends(get_db),
    _: str = Depends(require_operator),
) -> Response:
    csrf_token = _csrf(request)
    scanners = db.scalars(select(Scanner).order_by(Scanner.name)).all()
    return templates.TemplateResponse(
        request,
        "scanners.html",
        {"csrf_token": csrf_token, "scanners": scanners},
    )


@router.get("/orders", response_class=HTMLResponse)
async def orders_page(
    request: Request,
    symbol: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    _: str = Depends(require_operator),
) -> Response:
    query = (
        select(ProposedOrder, BrokerOrder)
        .outerjoin(BrokerOrder, BrokerOrder.proposed_order_id == ProposedOrder.id)
        .order_by(desc(ProposedOrder.created_at))
    )
    if symbol:
        query = query.where(ProposedOrder.symbol == symbol.strip().upper())
    if status:
        query = query.where(BrokerOrder.state == status.strip().upper())

    rows = db.execute(query.limit(100)).all()
    orders = [
        {
            "created_at": prop.created_at,
            "symbol": prop.symbol,
            "exchange": prop.exchange,
            "action": prop.action.value,
            "quantity": prop.quantity,
            "limit_price": prop.limit_price,
            "mode": prop.mode.value,
            "broker_order_id": broker.broker_order_id if broker else None,
            "status": broker.state.value if broker else "PENDING",
            "message": broker.status_message if broker else None,
        }
        for prop, broker in rows
    ]
    return templates.TemplateResponse(
        request,
        "orders.html",
        {
            "orders": orders,
            "filter_symbol": symbol,
            "filter_status": status,
        },
    )


@router.get("/signals", response_class=HTMLResponse)
async def signals_page(
    request: Request,
    db: Session = Depends(get_db),
    _: str = Depends(require_operator),
) -> Response:
    signals = db.scalars(
        select(SignalInbox).order_by(desc(SignalInbox.received_at)).limit(100)
    ).all()
    return templates.TemplateResponse(request, "signals.html", {"signals": signals})


@router.get("/audit", response_class=HTMLResponse)
async def audit_page(
    request: Request,
    db: Session = Depends(get_db),
    _: str = Depends(require_operator),
) -> Response:
    audits = db.scalars(select(AuditEvent).order_by(desc(AuditEvent.created_at)).limit(100)).all()
    return templates.TemplateResponse(request, "audit.html", {"audits": audits})


# ---------------- Controls API ----------------


@router.post("/api/controls/global-pause")
async def toggle_global_pause(
    request: Request,
    paused: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    _: str = Depends(require_operator),
) -> Response:
    verify_csrf(request, csrf_token)
    settings: Settings = request.app.state.settings
    new_val = paused.lower() == "true"
    settings.global_pause = new_val

    db.add(
        AuditEvent(
            actor="owner",
            event_type="controls.global_pause_toggled",
            object_type="system",
            details={"paused": new_val},
        )
    )
    db.commit()
    return RedirectResponse(url="/admin", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/api/controls/live-mode")
async def toggle_live_mode(
    request: Request,
    enabled: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    _: str = Depends(require_operator),
) -> Response:
    verify_csrf(request, csrf_token)
    settings: Settings = request.app.state.settings
    new_val = enabled.lower() == "true"

    if new_val:
        # Validate live preconditions
        if settings.global_pause:
            raise HTTPException(
                status_code=400,
                detail="Cannot enable live trading while emergency global pause is active.",
            )
        credential = db.get(BrokerCredential, 1)
        if not credential or credential.expires_at.replace(tzinfo=UTC) <= datetime.now(UTC):
            raise HTTPException(
                status_code=400,
                detail="Cannot enable live trading without an active, unexpired Zerodha Kite session.",
            )

        enabled_scanners = db.scalars(select(Scanner).where(Scanner.enabled == True)).all()  # noqa: E712
        if not enabled_scanners:
            raise HTTPException(
                status_code=400,
                detail="Cannot enable live trading without at least one enabled scanner.",
            )
        for s in enabled_scanners:
            if s.action == TradeAction.BUY and (s.rupee_amount is None or s.rupee_amount <= 0):
                raise HTTPException(
                    status_code=400,
                    detail=f"Scanner '{s.name}' is missing a valid rupee budget for BUY.",
                )
            if s.action == TradeAction.PPB and (s.ppb_percent is None or s.ppb_percent <= 0):
                raise HTTPException(
                    status_code=400,
                    detail=f"Scanner '{s.name}' is missing a valid PPB percentage.",
                )
            if not s.live_validated:
                raise HTTPException(
                    status_code=400,
                    detail=f"Scanner '{s.name}' must complete dry-run validation before live activation.",
                )

    settings.live_enabled = new_val
    db.add(
        AuditEvent(
            actor="owner",
            event_type="controls.live_mode_toggled",
            object_type="system",
            details={"live_enabled": new_val},
        )
    )
    db.commit()
    return RedirectResponse(url="/admin", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/api/controls/approval-bypass")
async def toggle_approval_bypass(
    request: Request,
    bypass: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    _: str = Depends(require_operator),
) -> Response:
    verify_csrf(request, csrf_token)
    settings: Settings = request.app.state.settings
    new_val = bypass.lower() == "true"
    settings.approval_bypass_enabled = new_val

    db.add(
        AuditEvent(
            actor="owner",
            event_type="controls.approval_bypass_toggled",
            object_type="system",
            details={"bypass_enabled": new_val},
        )
    )
    db.commit()
    return RedirectResponse(url="/admin", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/api/scanners")
async def create_scanner(
    request: Request,
    name: str = Form(...),
    action: str = Form(...),
    exchange: str = Form(...),
    symbol_field: str = Form("symbol"),
    rupee_amount: Decimal | None = Form(None),
    ppb_percent: Decimal | None = Form(None),
    price_buffer_percent: Decimal = Form(Decimal("0.25")),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    _: str = Depends(require_operator),
) -> Response:
    verify_csrf(request, csrf_token)
    secret_raw = secrets.token_urlsafe(32)
    scanner = Scanner(
        name=name.strip(),
        action=TradeAction(action),
        exchange=exchange.strip().upper(),
        symbol_field=symbol_field.strip(),
        secret_digest=digest_secret(secret_raw),
        rupee_amount=rupee_amount,
        ppb_percent=ppb_percent,
        price_buffer_percent=price_buffer_percent,
        enabled=True,
        live_validated=False,
    )
    db.add(scanner)
    db.add(
        AuditEvent(
            actor="owner",
            event_type="scanner.created",
            object_type="scanner",
            object_id=str(scanner.id),
            details={"name": scanner.name, "action": scanner.action.value},
        )
    )
    db.commit()
    return RedirectResponse(url="/admin/scanners", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/api/scanners/{scanner_id}/toggle")
async def toggle_scanner(
    request: Request,
    scanner_id: UUID,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    _: str = Depends(require_operator),
) -> Response:
    verify_csrf(request, csrf_token)
    scanner = db.get(Scanner, scanner_id)
    if scanner is None:
        raise HTTPException(status_code=404, detail="Scanner not found")
    scanner.enabled = not scanner.enabled
    db.add(
        AuditEvent(
            actor="owner",
            event_type="scanner.toggled",
            object_type="scanner",
            object_id=str(scanner.id),
            details={"enabled": scanner.enabled},
        )
    )
    db.commit()
    return RedirectResponse(url="/admin/scanners", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/api/scanners/{scanner_id}/validate-live")
async def mark_scanner_live_validated(
    request: Request,
    scanner_id: UUID,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
    _: str = Depends(require_operator),
) -> Response:
    verify_csrf(request, csrf_token)
    scanner = db.get(Scanner, scanner_id)
    if scanner is None:
        raise HTTPException(status_code=404, detail="Scanner not found")
    scanner.live_validated = True
    db.add(
        AuditEvent(
            actor="owner",
            event_type="scanner.live_validated",
            object_type="scanner",
            object_id=str(scanner.id),
        )
    )
    db.commit()
    return RedirectResponse(url="/admin/scanners", status_code=status.HTTP_303_SEE_OTHER)
