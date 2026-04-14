"""
Configuration for Agent-Accountant SDR system.

Required env vars:
    TELEGRAM_API_ID      — integer, from https://my.telegram.org/apps
    TELEGRAM_API_HASH    — string,  from https://my.telegram.org/apps
    TELEGRAM_SESSION     — Telethon StringSession string (base64-encoded)
    ANTHROPIC_API_KEY    — Claude API key
    FOUNDER_CHAT_ID      — Telegram user ID for escalation alerts (integer)

Required env vars (continued):
    DATABASE_URL         — PostgreSQL DSN, e.g. postgresql://user:pass@host/db

Optional env vars:
    CUSTOMER_ID          — UUID for the single tenant (default: 00000000-0000-0000-0000-000000000001)
    TWOGIS_API_KEY       — 2GIS API key for Scout v2

Customer env vars (v1, single-tenant — used as fallback when DB is empty):
    CUSTOMER_ICP_DESCRIPTION
    CUSTOMER_LANGUAGE          — "ru" | "kz" | "ru+kz"
    CUSTOMER_SENDER_ACCOUNT    — phone number, e.g. "+77001234567"
    CUSTOMER_CALENDLY_URL
"""
import os

from dotenv import load_dotenv
from pydantic import BaseModel, field_validator

load_dotenv()


class CustomerConfig(BaseModel):
    """Per-customer configuration. In v1 loaded from env; v2 from PostgreSQL."""

    customer_id: str
    icp_description: str
    target_channels: list[str]
    language: str
    sender_account: str
    calendly_url: str
    active: bool = True

    @field_validator("target_channels")
    @classmethod
    def normalize_channels(cls, v: list[str]) -> list[str]:
        return [ch if ch.startswith("@") else f"@{ch}" for ch in v if ch.strip()]

    @field_validator("language")
    @classmethod
    def validate_language(cls, v: str) -> str:
        allowed = {"ru", "kz", "ru+kz"}
        if v not in allowed:
            raise ValueError(f"language must be one of {allowed}, got {v!r}")
        return v


class AppConfig:
    """Reads all configuration from environment variables. Raises on missing required vars."""

    def __init__(self) -> None:
        self.telegram_api_id: int = int(os.environ["TELEGRAM_API_ID"])
        self.telegram_api_hash: str = os.environ["TELEGRAM_API_HASH"]
        self.telegram_session: str = os.environ["TELEGRAM_SESSION"]
        self.anthropic_api_key: str = os.environ["ANTHROPIC_API_KEY"]
        self.openai_api_key: str = os.environ["OPENAI_API_KEY"]
        self.database_url: str = os.environ["DATABASE_URL"]
        self.customer_id: str = os.environ.get(
            "CUSTOMER_ID", "00000000-0000-0000-0000-000000000001"
        )
        self.founder_chat_id: int = int(os.environ.get("FOUNDER_CHAT_ID", "0"))
        self.twogis_api_key: str | None = os.environ.get("TWOGIS_API_KEY")
        self.bot_token: str = os.environ.get("TELEGRAM_BOT_TOKEN", "")


_config: AppConfig | None = None


def get_config() -> AppConfig:
    """Lazy singleton — constructed once per process."""
    global _config
    if _config is None:
        _config = AppConfig()
    return _config
