import os
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Sarateal"
    app_version: str = "0.3.0"
    environment: str = "development"

    # Browser origins allowed to call the API and open live sockets.
    cors_origins: list[str] = [
        "https://sarateal.simonmapper.co.ke",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    cors_origin_regex: str = r"https://sarateal-frontend(-[a-z0-9-]+)?\.vercel\.app"

    # HMAC secret for session tokens, OTP challenges and member pseudonyms.
    # Required outside development; rotating it signs everyone out.
    auth_secret: str | None = None
    session_ttl_hours: int = 24 * 7
    otp_ttl_seconds: int = 300
    otp_max_attempts: int = 5

    # SMS delivery for sign-in codes: "console" (development only) or
    # "africastalking".
    sms_provider: str = "console"
    africastalking_username: str | None = None
    africastalking_api_key: str | None = None
    africastalking_sender_id: str | None = None

    # Base64 Ed25519 private key seed (32 bytes) used to sign record receipts.
    receipt_signing_key: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def is_development(self) -> bool:
        # Never treat a hosted Render service as development, even if
        # ENVIRONMENT was left unset: dev mode echoes sign-in codes.
        if os.environ.get("RENDER"):
            return False

        return self.environment.lower() in {"development", "dev", "local", "test"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
