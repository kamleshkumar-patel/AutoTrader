"""Contract tests for Meta WhatsApp webhooks, challenge verification, and signatures."""

import json

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from autotrader.api.app import create_app, hash_password
from autotrader.core.config import Settings
from autotrader.core.database import Base, get_db


@pytest.fixture
def whatsapp_client() -> tuple[AsyncClient, str, str]:
    verify_token = "test_meta_verify_token"
    app_secret = "test_meta_app_secret_123"

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    db = Session(bind=engine)

    settings = Settings(
        database_url="sqlite:///:memory:",
        session_secret=SecretStr("supersecrettestsessionkey123456789"),
        owner_password_hash=hash_password("admin123"),
        whatsapp_verify_token=SecretStr(verify_token),
        whatsapp_app_secret=SecretStr(app_secret),
        whatsapp_approver_phone="+919876543210",
        session_cookie_secure=False,
    )
    app = create_app(settings)
    app.dependency_overrides[get_db] = lambda: db

    transport = ASGITransport(app=app)
    client = AsyncClient(transport=transport, base_url="http://test")
    return client, verify_token, app_secret


@pytest.mark.asyncio
async def test_whatsapp_subscription_challenge_success(
    whatsapp_client: tuple[AsyncClient, str, str],
) -> None:
    client, verify_token, _ = whatsapp_client
    res = await client.get(
        "/hooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": verify_token,
            "hub.challenge": "challenge_string_12345",
        },
    )
    assert res.status_code == 200
    assert res.text == "challenge_string_12345"


@pytest.mark.asyncio
async def test_whatsapp_subscription_challenge_invalid_token(
    whatsapp_client: tuple[AsyncClient, str, str],
) -> None:
    client, _, _ = whatsapp_client
    res = await client.get(
        "/hooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong_token",
            "hub.challenge": "challenge_xyz",
        },
    )
    assert res.status_code == 403


@pytest.mark.asyncio
async def test_whatsapp_callback_invalid_signature_rejected(
    whatsapp_client: tuple[AsyncClient, str, str],
) -> None:
    client, _, _ = whatsapp_client
    payload = json.dumps({"entry": []})
    res = await client.post(
        "/hooks/whatsapp",
        content=payload,
        headers={"X-Hub-Signature-256": "sha256=invalid_signature_hex"},
    )
    assert res.status_code == 403
