"""Contract tests for ChartInk webhook intake and authentication."""

from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from autotrader.api.app import create_app, hash_password
from autotrader.core.config import Settings
from autotrader.core.database import Base, get_db
from autotrader.core.models import Scanner, TradeAction
from autotrader.core.security import digest_secret


@pytest.fixture
def webhook_client() -> tuple[AsyncClient, Session, str]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)

    raw_secret = "valid_scanner_secret_123"
    scanner = Scanner(
        name="Webhook Scanner",
        action=TradeAction.BUY,
        exchange="NSE",
        symbol_field="symbol",
        identity_fields=["time"],
        secret_digest=digest_secret(raw_secret),
        rupee_amount=Decimal("10000"),
        price_buffer_percent=Decimal("0.5"),
        enabled=True,
    )
    db.add(scanner)
    db.commit()

    settings = Settings(
        session_secret=SecretStr("supersecrettestsessionkey123456789"),
        owner_password_hash=hash_password("admin123"),
        encryption_key=SecretStr("7q1Vw2K6uM5nJ8pX4tYb9rE3zL0vC2xA1dF8gH4jK7s="),
        session_cookie_secure=False,
    )
    app = create_app(settings)
    app.dependency_overrides[get_db] = lambda: db

    transport = ASGITransport(app=app)
    client = AsyncClient(transport=transport, base_url="http://test")
    return client, db, raw_secret


@pytest.mark.asyncio
async def test_chartink_webhook_valid_payload(
    webhook_client: tuple[AsyncClient, Session, str],
) -> None:
    client, db, secret = webhook_client
    payload = {
        "stocks": [
            {"symbol": "INFY", "time": "09:30:00"},
            {"symbol": "TCS", "time": "09:30:00"},
        ]
    }
    res = await client.post(f"/hooks/chartink/{secret}", json=payload)
    assert res.status_code == 202
    data = res.json()
    assert data["accepted"] == ["INFY", "TCS"]
    assert data["duplicates"] == []


@pytest.mark.asyncio
async def test_chartink_webhook_duplicate_payload_rejected(
    webhook_client: tuple[AsyncClient, Session, str],
) -> None:
    client, db, secret = webhook_client
    payload = {"stocks": [{"symbol": "WIPRO", "time": "10:00:00"}]}
    res1 = await client.post(f"/hooks/chartink/{secret}", json=payload)
    assert res1.status_code == 202
    assert res1.json()["accepted"] == ["WIPRO"]

    # Second delivery with same identity digest -> returned as duplicate
    res2 = await client.post(f"/hooks/chartink/{secret}", json=payload)
    assert res2.status_code == 202
    assert res2.json()["duplicates"] == ["WIPRO"]


@pytest.mark.asyncio
async def test_chartink_webhook_invalid_secret_404(
    webhook_client: tuple[AsyncClient, Session, str],
) -> None:
    client, db, _ = webhook_client
    res = await client.post(
        "/hooks/chartink/unknown_secret_xyz", json={"stocks": [{"symbol": "INFY"}]}
    )
    assert res.status_code == 404
