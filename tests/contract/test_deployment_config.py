"""Contract tests for deployment configuration validation and secret safety."""

import pytest
from pydantic import SecretStr

from autotrader.core.config import Settings


def test_live_mode_refuses_startup_without_prerequisites() -> None:
    # Cannot enable live trading while global pause is active
    with pytest.raises(ValueError, match="global pause"):
        Settings(
            live_enabled=True,
            global_pause=True,
            configured_zerodha_user_id="AB1234",
            order_worker_enabled=True,
        )

    # Cannot enable live trading without worker enabled or user ID
    with pytest.raises(ValueError, match="worker and configured Zerodha account"):
        Settings(
            live_enabled=True,
            global_pause=False,
            configured_zerodha_user_id=None,
            order_worker_enabled=False,
        )

    # Cannot enable live trading without PostgreSQL
    with pytest.raises(ValueError, match="requires PostgreSQL"):
        Settings(
            live_enabled=True,
            global_pause=False,
            configured_zerodha_user_id="AB1234",
            order_worker_enabled=True,
            database_url="sqlite:///autotrader.db",
        )


def test_secrets_redacted_in_string_representations() -> None:
    settings = Settings(
        session_secret=SecretStr("supersecrettoken12345"),
        encryption_key=SecretStr("secretfernetkey"),
        kite_api_secret=SecretStr("kitepass123"),
        whatsapp_access_token=SecretStr("metaappsecret"),
    )
    repr_str = repr(settings)
    str_val = str(settings)

    for secret in ["supersecrettoken12345", "secretfernetkey", "kitepass123", "metaappsecret"]:
        assert secret not in repr_str
        assert secret not in str_val
        assert "**********" in repr_str or "SecretStr('**********')" in repr_str
