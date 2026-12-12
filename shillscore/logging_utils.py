"""Logging setup and credential redaction."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

_BOT_TOKEN_PATTERN = re.compile(r"(?i)(?<![A-Za-z0-9_])(?:bot)?\d+:[A-Za-z0-9_-]+")
_CG_HEADER_PATTERN = re.compile(
    r"(?i)(x-cg-pro-api-key[\"']?\s*[:=]\s*[\"']?)([^\s,\"'}]+)"
)


class CredentialRedactionFilter(logging.Filter):
    """Redact Telegram tokens and CoinGecko API keys from log records."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self.secrets = tuple(secret for secret in secrets if secret)

    def _redact(self, text: str) -> str:
        text = _BOT_TOKEN_PATTERN.sub("[REDACTED]", text)
        text = _CG_HEADER_PATTERN.sub(r"\1[REDACTED]", text)
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self._redact(record.getMessage())
        record.args = ()
        if record.exc_info:
            record.exc_text = self._redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = self._redact(record.exc_text)
        return True


def configure_logging(secrets: Iterable[str] = ()) -> None:
    """Configure application logging and redact secrets from every root handler."""
    logging.basicConfig(
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        level=logging.INFO,
    )
    redactor = CredentialRedactionFilter(secrets)
    for handler in logging.getLogger().handlers:
        if not any(isinstance(item, CredentialRedactionFilter) for item in handler.filters):
            handler.addFilter(redactor)
        else:
            for item in handler.filters:
                if isinstance(item, CredentialRedactionFilter):
                    item.secrets = tuple(dict.fromkeys((*item.secrets, *redactor.secrets)))

    for logger_name in ("httpx", "httpcore", "telegram"):
        logging.getLogger(logger_name).setLevel(logging.WARNING)
