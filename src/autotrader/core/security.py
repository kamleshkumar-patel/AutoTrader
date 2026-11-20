"""Session authentication, CSRF protection, and secret handling."""

import hashlib
import hmac
import secrets

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request, status
from itsdangerous import BadSignature, URLSafeTimedSerializer

from autotrader.core.config import Settings


class SecurityError(ValueError):
    """Raised when a security configuration or token is invalid."""


def digest_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def secret_matches(value: str, expected_digest: str) -> bool:
    return hmac.compare_digest(digest_secret(value), expected_digest)


def encrypt_secret(value: str, settings: Settings) -> str:
    key = settings.encryption_key
    if key is None:
        raise SecurityError("AUTOTRADER_ENCRYPTION_KEY is required to store credentials")
    return (
        Fernet(key.get_secret_value().encode("ascii"))
        .encrypt(value.encode("utf-8"))
        .decode("ascii")
    )


def decrypt_secret(value: str, settings: Settings) -> str:
    key = settings.encryption_key
    if key is None:
        raise SecurityError("AUTOTRADER_ENCRYPTION_KEY is required to read credentials")
    try:
        return (
            Fernet(key.get_secret_value().encode("ascii"))
            .decrypt(value.encode("ascii"))
            .decode("utf-8")
        )
    except (InvalidToken, ValueError) as exc:
        raise SecurityError("Stored credential could not be decrypted") from exc


def new_one_time_token() -> str:
    return secrets.token_urlsafe(32)


def verify_csrf(request: Request, submitted: str) -> None:
    expected = request.session.get("csrf_token")
    if not isinstance(expected, str) or not hmac.compare_digest(expected, submitted):
        raise SecurityError("CSRF validation failed")


def require_operator(request: Request) -> str:
    """Return the signed-in operator identity or reject the request."""
    operator = request.session.get("operator")
    if operator != "owner":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required"
        )
    return str(operator)


class SessionSigner:
    """Signs opaque operator sessions with a separately configured key."""

    def __init__(self, settings: Settings) -> None:
        if settings.session_secret is None:
            raise SecurityError("AUTOTRADER_SESSION_SECRET is required")
        self._serializer = URLSafeTimedSerializer(settings.session_secret.get_secret_value())
        self._max_age = settings.session_max_age_seconds

    def issue(self, operator_id: str) -> str:
        return str(self._serializer.dumps({"sub": operator_id, "nonce": new_one_time_token()}))

    def read(self, value: str) -> str | None:
        try:
            payload = self._serializer.loads(value, max_age=self._max_age)
        except BadSignature:
            return None
        subject = payload.get("sub") if isinstance(payload, dict) else None
        return subject if isinstance(subject, str) else None
