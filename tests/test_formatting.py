"""Tests for Telegram reply formatting and metric descriptions."""

from shillscore.coingecko import TokenSnapshot
from shillscore.db import LoggedCheckResult
from shillscore.formatting import format_help_message, format_verdict_reply
from shillscore.rules import evaluate_snapshot


def test_format_verdict_reply_uses_exact_metric_names():
    snap = TokenSnapshot(
        address="DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
        found=True,
        name="Bonk",
        symbol="BONK",
        price_usd=0.000025,
        liquidity_usd=100_000.0,
        volume_24h_usd=75_000.0,
        pool_age_hours=120.0,
        top10_holders_pct=20.0,
        mint_authority="no",
        freeze_authority="no",
        primary_pool_name="BONK / SOL",
    )
    verdict = evaluate_snapshot(snap)
    logged = LoggedCheckResult(
        check_id=1,
        is_first_group_call=True,
        original_sharer_name=None,
        original_called_at=None,
    )

    reply = format_verdict_reply(snap, verdict, logged, "Alice")

    assert "Primary Pool: <b>BONK / SOL</b>" in reply
    assert "<b>Token Liquidity (Total Reserve):</b>" in reply
    assert "<b>Token 24h Volume:</b>" in reply
    assert "<b>Oldest Pool Age:</b>" in reply
    assert "<b>Top-10 Holders (% Supply):</b>" in reply
    assert "<b>Mint Authority:</b>" in reply
    assert "<b>Freeze Authority:</b>" in reply


def test_format_help_message_uses_exact_metric_names():
    help_text = format_help_message()

    assert "<b>Token Liquidity (Total Reserve):</b>" in help_text
    assert "<b>Token 24h Volume:</b>" in help_text
    assert "<b>Oldest Pool Age:</b>" in help_text
    assert "<b>Top-10 Holders (% Supply):</b>" in help_text
    assert "<b>Mint Authority:</b>" in help_text
    assert "<b>Freeze Authority:</b>" in help_text
