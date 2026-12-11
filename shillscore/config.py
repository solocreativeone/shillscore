"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

DEFAULT_COINGECKO_BASE_URL = "https://pro-api.coingecko.com/api/v3"
DEFAULT_DATABASE_PATH = "data/shillscore.db"
DEFAULT_RECHECK_POLL_SECONDS = 30
DEFAULT_HTTP_TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True)
class Config:
    """Runtime configuration for the ShillScore bot."""

    telegram_bot_token: str
    coingecko_api_key: str
    coingecko_base_url: str = DEFAULT_COINGECKO_BASE_URL
    database_path: str = DEFAULT_DATABASE_PATH
    recheck_poll_seconds: int = DEFAULT_RECHECK_POLL_SECONDS
    http_timeout_seconds: float = DEFAULT_HTTP_TIMEOUT_SECONDS


def load_config(env_file: str | None = ".env") -> Config:
    """Load configuration from an optional .env file and environment variables."""
    if env_file:
        load_dotenv(dotenv_path=env_file, override=False)

    telegram_bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    coingecko_api_key = os.getenv("COINGECKO_API_KEY", "").strip()

    if not telegram_bot_token:
        raise ValueError("TELEGRAM_BOT_TOKEN is required in environment or .env")
    if not coingecko_api_key:
        raise ValueError("COINGECKO_API_KEY is required in environment or .env")

    base_url = os.getenv("COINGECKO_BASE_URL", DEFAULT_COINGECKO_BASE_URL).strip().rstrip("/")
    database_path = os.getenv("DATABASE_PATH", DEFAULT_DATABASE_PATH).strip()
    recheck_poll_seconds = int(
        os.getenv("RECHECK_POLL_SECONDS", str(DEFAULT_RECHECK_POLL_SECONDS)).strip()
    )
    http_timeout_seconds = float(
        os.getenv("HTTP_TIMEOUT_SECONDS", str(DEFAULT_HTTP_TIMEOUT_SECONDS)).strip()
    )

    if recheck_poll_seconds < 1:
        raise ValueError("RECHECK_POLL_SECONDS must be >= 1")
    if http_timeout_seconds <= 0:
        raise ValueError("HTTP_TIMEOUT_SECONDS must be > 0")

    return Config(
        telegram_bot_token=telegram_bot_token,
        coingecko_api_key=coingecko_api_key,
        coingecko_base_url=base_url or DEFAULT_COINGECKO_BASE_URL,
        database_path=database_path or DEFAULT_DATABASE_PATH,
        recheck_poll_seconds=recheck_poll_seconds,
        http_timeout_seconds=http_timeout_seconds,
    )
