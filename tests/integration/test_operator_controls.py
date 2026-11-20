"""Integration tests for operator controls, interlocks, and audit records."""

from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from autotrader.api.app import create_app, hash_password
from autotrader.core.config import Settings
from autotrader.core.database import Base, get_db
from autotrader.core.models import AuditEvent, Scanner


@pytest.fixture
def auth_client() -> tuple[AsyncClient, Session, str]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)

    settings = Settings(
        session_secret=SecretStr("supersecrettestsessionkey123456789"),
        owner_password_hash=hash_password("masterpwd"),
        encryption_key=SecretStr("7q1Vw2K6uM5nJ8pX4tYb9rE3zL0vC2xA1dF8gH4jK7s="),
        global_pause=False,
        live_enabled=False,
        session_cookie_secure=False,
    )

    app = create_app(settings)
    app.dependency_overrides[get_db] = lambda: db

    transport = ASGITransport(app=app)
    client = AsyncClient(transport=transport, base_url="http://test")
    return client, db, "masterpwd"


@pytest.mark.asyncio
async def test_scanner_lifecycle_and_audit(auth_client: tuple[AsyncClient, Session, str]) -> None:
    client, db, password = auth_client
    await client.post("/admin/login", data={"password": password})
    csrf = (await client.get("/admin/csrf")).json()["csrf_token"]

    # 1. Create a scanner
    res = await client.post(
        "/admin/api/scanners",
        data={
            "name": "Intraday Momentum",
            "action": "BUY",
            "exchange": "NSE",
            "symbol_field": "symbol",
            "rupee_amount": "15000",
            "price_buffer_percent": "0.3",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )
    assert res.status_code == 303

    scanner = db.scalar(select(Scanner).where(Scanner.name == "Intraday Momentum"))
    assert scanner is not None
    assert scanner.rupee_amount == Decimal("15000")
    assert not scanner.live_validated

    # Verify audit record
    audit = db.scalar(select(AuditEvent).where(AuditEvent.event_type == "scanner.created"))
    assert audit is not None
    assert audit.actor == "owner"

    # 2. Toggle scanner
    toggle_res = await client.post(
        f"/admin/api/scanners/{scanner.id}/toggle",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert toggle_res.status_code == 303
    db.refresh(scanner)
    assert not scanner.enabled

    # 3. Mark live validated
    val_res = await client.post(
        f"/admin/api/scanners/{scanner.id}/validate-live",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert val_res.status_code == 303
    db.refresh(scanner)
    assert scanner.live_validated


@pytest.mark.asyncio
async def test_global_pause_toggle_and_audit(auth_client: tuple[AsyncClient, Session, str]) -> None:
    client, db, password = auth_client
    await client.post("/admin/login", data={"password": password})
    csrf = (await client.get("/admin/csrf")).json()["csrf_token"]

    # Toggle pause on
    res = await client.post(
        "/admin/api/controls/global-pause",
        data={"paused": "true", "csrf_token": csrf},
        follow_redirects=False,
    )
    assert res.status_code == 303

    audit = db.scalar(
        select(AuditEvent).where(AuditEvent.event_type == "controls.global_pause_toggled")
    )
    assert audit is not None
    assert audit.details["paused"] is True
