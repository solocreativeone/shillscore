"""Tests for log credential redaction."""

import io
import logging

from shillscore.logging_utils import CredentialRedactionFilter


def test_log_url_redacts_telegram_token():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(CredentialRedactionFilter(("fake-coingecko-secret",)))
    logger = logging.getLogger("test.credential_redaction")
    logger.setLevel(logging.WARNING)
    logger.propagate = False
    logger.addHandler(handler)
    try:
        logger.warning(
            "Request failed: https://api.telegram.org/bot123456:FakeTokenSecret987654321/getMe"
            " with x-cg-pro-api-key: fake-coingecko-secret"
        )
    finally:
        logger.removeHandler(handler)
        handler.close()

    output = stream.getvalue()
    assert "123456:FakeTokenSecret987654321" not in output
    assert "/[REDACTED]/getMe" in output
    assert "fake-coingecko-secret" not in output
    assert "x-cg-pro-api-key: [REDACTED]" in output
