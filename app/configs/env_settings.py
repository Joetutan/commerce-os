from functools import cache
from pathlib import Path
from typing import Any, Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Application settings sourced from the environment or `.env`.

    Field names map to upper-case variables, so `database_url` reads
    `DATABASE_URL`. Unknown variables are ignored.
    """

    # Infrastructure
    database_url: str
    redis_url: str

    # JWT
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 30

    # Payment provider
    payment_provider: Literal["stripe", "fake"] | None = None
    payment_provider_api_key: SecretStr | None = None
    payment_provider_webhook_secret: SecretStr | None = None
    payment_success_url: str | None = None
    payment_cancel_url: str | None = None

    payment_provider_api_version: str | None = None
    payment_provider_timeout_seconds: float = 10.0
    payment_provider_max_retries: int = 2
    payment_session_expires_minutes: int = 30
    payment_webhook_tolerance_seconds: int = 300

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @model_validator(mode="before")
    @classmethod
    def _drop_comment_values(cls, values: Any) -> Any:
        """Treat comment-only payment values as unset.

        `.env` files sometimes keep the description on the same line, as in
        `PAYMENT_PROVIDER_TIMEOUT_SECONDS=#Timeout`. Dropping those values lets
        the field default apply instead of failing validation.
        """
        if not isinstance(values, dict):
            return values

        cleaned: dict[Any, Any] = {}
        for key, value in values.items():
            if (
                isinstance(key, str)
                and key.lower().startswith("payment_")
                and isinstance(value, str)
            ):
                stripped = value.strip()
                if stripped == "" or stripped.startswith("#"):
                    continue
            cleaned[key] = value
        return cleaned


@cache
def get_settings() -> Settings:
    """
    Return the cached settings instance.
    Because it is cached, changing `.env` requires a process restart.
    """
    return Settings()
