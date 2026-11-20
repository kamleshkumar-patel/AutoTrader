"""Environment-backed application configuration."""

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings are loaded from the environment; live execution is opt-in."""

    model_config = SettingsConfigDict(env_prefix="AUTOTRADER_", env_file=".env", extra="ignore")

    app_name: str = "AutoTrader"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://autotrader:autotrader@localhost/autotrader"
    session_secret: SecretStr | None = None
    encryption_key: SecretStr | None = None
    owner_password_hash: str | None = None
    configured_zerodha_user_id: str | None = None
    kite_api_key: str | None = None
    kite_api_secret: SecretStr | None = None
    chartink_public_base_url: str | None = None
    whatsapp_access_token: SecretStr | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_app_secret: SecretStr | None = None
    whatsapp_verify_token: SecretStr | None = None
    whatsapp_approver_phone: str | None = None
    whatsapp_template_name: str | None = None
    whatsapp_template_language: str = "en"
    whatsapp_graph_api_version: str = "v27.0"
    live_enabled: bool = False
    approval_bypass_enabled: bool = False
    global_pause: bool = True
    order_worker_enabled: bool = False
    session_cookie_secure: bool = True
    session_cookie_name: str = "autotrader_session"
    session_max_age_seconds: int = Field(default=28_800, ge=300, le=86_400)

    @field_validator("database_url")
    @classmethod
    def reject_plaintext_postgres(cls, value: str) -> str:
        if value.startswith("postgres://"):
            return "postgresql+psycopg://" + value.removeprefix("postgres://")
        if value.startswith("postgresql://"):
            return "postgresql+psycopg://" + value.removeprefix("postgresql://")
        return value

    @model_validator(mode="after")
    def keep_live_mode_closed_without_prerequisites(self) -> "Settings":
        if self.live_enabled and self.global_pause:
            raise ValueError("live execution cannot be enabled while the global pause is active")
        if self.live_enabled and (
            not self.order_worker_enabled or not self.configured_zerodha_user_id
        ):
            raise ValueError(
                "live execution requires an enabled worker and configured Zerodha account"
            )
        if self.live_enabled and not self.database_url.startswith("postgresql+psycopg://"):
            raise ValueError("live execution requires PostgreSQL")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
