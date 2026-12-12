"""Entrypoint for running the ShillScore Telegram bot."""

from __future__ import annotations

import logging
import sys

from telegram import Update

from shillscore.bot import build_application
from shillscore.config import load_config
from shillscore.logging_utils import configure_logging


def main() -> int:
    try:
        config = load_config()
    except ValueError as exc:
        configure_logging()
        logging.error("Configuration error: %s", exc)
        return 1

    configure_logging((config.telegram_bot_token, config.coingecko_api_key))
    app = build_application(config)
    logging.info("Starting ShillScore bot (db=%s)", config.database_path)
    app.run_polling(allowed_updates=Update.ALL_TYPES)
    return 0


if __name__ == "__main__":
    sys.exit(main())
