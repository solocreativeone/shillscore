"""Entrypoint for running the ShillScore Telegram bot."""

from __future__ import annotations

import logging
import sys

from telegram import Update

from shillscore.bot import build_application
from shillscore.config import load_config


def main() -> int:
    logging.basicConfig(
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        level=logging.INFO,
    )
    try:
        config = load_config()
    except ValueError as exc:
        logging.error("Configuration error: %s", exc)
        return 1

    app = build_application(config)
    logging.info("Starting ShillScore bot (db=%s)", config.database_path)
    app.run_polling(allowed_updates=Update.ALL_TYPES)
    return 0


if __name__ == "__main__":
    sys.exit(main())
