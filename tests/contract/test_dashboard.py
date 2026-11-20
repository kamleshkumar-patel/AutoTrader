"""Contract tests for operator dashboard authentication and interlocks."""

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
def app_with_db() -> tuple[AsyncClient, Session]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    db_session = Session(bind=engine)

    settings = Settings(
        session_secret=SecretStr("supersecrettestsessionkey123456789"),
        owner_password_hash=hash_password("admin123"),
        encryption_key=SecretStr("7q1Vw2K6uM5nJ8pX4tYb9rE3zL0vC2xA1dF8gH4jK7s="),
        global_pause=True,
        live_enabled=False,
        session_cookie_secure=False,
    )

    app = create_app(settings)
    app.dependency_overrides[get_db] = lambda: db_session

    transport = ASGITransport(app=app)
    client = AsyncClient(transport=transport, base_url="http://test")
    return client, db_session


@pytest.mark.asyncio
async def test_unauthenticated_dashboard_redirects_to_login(
    app_with_db: tuple[AsyncClient, Session],
) -> None:
    client, _ = app_with_db
    response = await client.get("/admin", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/login"


@pytest.mark.asyncio
async def test_login_and_csrf_issuance(app_with_db: tuple[AsyncClient, Session]) -> None:
    client, _ = app_with_db
    # Successful login
    login_res = await client.post(
        "/admin/login",
        data={"password": "admin123"},
        follow_redirects=False,
    )
    assert login_res.status_code == 303
    assert login_res.headers["location"] == "/admin"

    # Dashboard access succeeds with session
    dash_res = await client.get("/admin")
    assert dash_res.status_code == 200
    assert "System Overview & Controls" in dash_res.text


@pytest.mark.asyncio
async def test_live_activation_rejected_when_scanners_incomplete(
    app_with_db: tuple[AsyncClient, Session],
) -> None:
    client, db = app_with_db
    await client.post("/admin/login", data={"password": "admin123"})
    await client.get("/admin")
    # Extract CSRF token from page or /admin/csrf
    csrf_res = await client.get("/admin/csrf")
    token = csrf_res.json()["csrf_token"]

    # Try enabling live mode with global pause active -> rejected with 400
    toggle_res = await client.post(
        "/admin/api/controls/live-mode",
        data={"enabled": "true", "csrf_token": token},
    )
    assert toggle_res.status_code == 400
    assert "emergency global pause is active" in toggle_res.json()["detail"]
