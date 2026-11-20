"""FastAPI application and protected operator session endpoints."""

import base64
import hashlib
import hmac
import secrets

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, SecretStr
from starlette.middleware.sessions import SessionMiddleware

from autotrader.api.chartink import router as chartink_router
from autotrader.api.kite_auth import router as kite_auth_router
from autotrader.api.kite_postback import router as kite_postback_router
from autotrader.api.whatsapp import router as whatsapp_router
from autotrader.core.config import Settings, get_settings
from autotrader.core.security import (
    SecurityError,
    new_one_time_token,
    require_operator,
    verify_csrf,
)
from autotrader.web.dashboard import router as dashboard_router


class LoginRequest(BaseModel):
    password: SecretStr


def verify_password(password: str, encoded: str | None) -> bool:
    """Verify a scrypt password record encoded as scrypt$salt$digest."""
    if not encoded:
        return False
    try:
        algorithm, salt, expected = encoded.split("$", maxsplit=2)
        if algorithm != "scrypt":
            return False
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt.encode("ascii"), n=2**14, r=8, p=1, dklen=32
        )
        expected_bytes = base64.urlsafe_b64decode(expected.encode("ascii"))
        return hmac.compare_digest(actual, expected_bytes)
    except (ValueError, TypeError):
        return False


def hash_password(password: str) -> str:
    """Create a salted scrypt password record for initial operator setup."""
    salt = secrets.token_urlsafe(18)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt.encode("ascii"), n=2**14, r=8, p=1, dklen=32
    )
    encoded = base64.urlsafe_b64encode(digest).decode("ascii")
    return f"scrypt${salt}${encoded}"


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or get_settings()
    if config.session_secret is None:
        raise RuntimeError("Set AUTOTRADER_SESSION_SECRET before starting the dashboard")
    if config.owner_password_hash is None:
        raise RuntimeError("Set AUTOTRADER_OWNER_PASSWORD_HASH before starting the dashboard")

    app = FastAPI(title=config.app_name, docs_url=None, redoc_url=None)
    app.state.settings = config
    app.include_router(chartink_router)
    app.include_router(whatsapp_router)
    app.include_router(kite_auth_router)
    app.include_router(kite_postback_router)
    app.include_router(dashboard_router)
    app.add_middleware(
        SessionMiddleware,
        secret_key=config.session_secret.get_secret_value(),
        session_cookie=config.session_cookie_name,
        max_age=config.session_max_age_seconds,
        same_site="strict",
        https_only=config.session_cookie_secure,
    )

    @app.exception_handler(SecurityError)
    async def security_error_handler(_: Request, exc: SecurityError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": str(exc)})

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "mode": "live" if config.live_enabled else "dry-run"}

    @app.get("/admin/csrf")
    async def issue_csrf(request: Request) -> dict[str, str]:
        token = request.session.get("csrf_token")
        if not isinstance(token, str):
            token = new_one_time_token()
            request.session["csrf_token"] = token
        return {"csrf_token": token}

    @app.post("/admin/session")
    async def login(body: LoginRequest, request: Request, response: Response) -> dict[str, str]:
        if not verify_password(body.password.get_secret_value(), config.owner_password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials"
            )
        request.session.clear()
        request.session["operator"] = "owner"
        request.session["csrf_token"] = new_one_time_token()
        response.headers["Cache-Control"] = "no-store"
        return {"status": "authenticated"}

    @app.delete("/admin/session")
    async def logout(
        request: Request,
        response: Response,
        _: str = Depends(require_operator),
        csrf_token: str = Header(alias="X-CSRF-Token"),
    ) -> dict[str, str]:
        verify_csrf(request, csrf_token)
        request.session.clear()
        response.headers["Cache-Control"] = "no-store"
        return {"status": "signed-out"}

    @app.get("/admin/session")
    async def session_status(request: Request) -> dict[str, bool]:
        return {"authenticated": request.session.get("operator") == "owner"}

    return app


app: FastAPI | None
try:
    app = create_app()
except RuntimeError:
    app = None
