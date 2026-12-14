"""Tests for Telegram reply formatting, spacing, readability, and metric descriptions."""

from shillscore.coingecko import TokenSnapshot
from shillscore.db import (
    GroupLeaderboard,
    GroupStats,
    LoggedCheckResult,
    UnresolvedTokenInfo,
    UserShillScore,
    VerdictStats,
)
from shillscore.formatting import (
    ATTRIBUTION_LINE,
    MAX_TELEGRAM_CAPTION_LEN,
    format_help_message,
    format_leaderboard_reply,
    format_stats_reply,
    format_usage_check_message,
    format_verdict_reply,
)
from shillscore.rules import evaluate_snapshot


def _sample_snapshot(**overrides) -> TokenSnapshot:
    defaults = dict(
        address="DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
        found=True,
        name="Bonk",
        symbol="BONK",
        price_usd=0.000025,
        liquidity_usd=100_000.0,
        volume_24h_usd=75_000.0,
        pool_age_hours=120.0,
        top10_holders_pct=20.0,
        holders_count=5000,
        mint_authority="no",
        freeze_authority="no",
        primary_pool_name="BONK / SOL",
    )
    defaults.update(overrides)
    return TokenSnapshot(**defaults)


def test_format_verdict_reply_uses_exact_metric_names_and_scannable_layout():
    snap = _sample_snapshot()
    verdict = evaluate_snapshot(snap)
    logged = LoggedCheckResult(
        check_id=1,
        is_first_group_call=True,
        original_sharer_name=None,
        original_called_at=None,
    )

    reply = format_verdict_reply(snap, verdict, logged, "Alice")
    lines = reply.splitlines()

    assert "—" not in reply
    assert lines[0].startswith("🟢 <b>Verdict: PASS</b> - ")
    assert "Primary Pool: <b>BONK / SOL</b>" in reply
    assert "<b>Token Liquidity (Total Reserve):</b>" in reply
    assert "<b>Token 24h Volume:</b>" in reply
    assert "<b>Oldest Pool Age:</b>" in reply
    assert "<b>Top-10 Holders (% Supply):</b>" in reply
    assert "<b>Mint Authority:</b>" in reply
    assert "<b>Freeze Authority:</b>" in reply
    assert "GT Score (CoinGecko):" not in reply

    # One line per metric inside Safety Checks, with blank-line spacing around sections
    checks_idx = lines.index("<b>Safety Checks</b>")
    assert lines[checks_idx - 1] == ""
    metric_lines = lines[checks_idx + 1 : checks_idx + 7]
    assert len(metric_lines) == 6
    assert all(line.startswith("✅ <b>") for line in metric_lines)
    assert lines[-2] == ""
    assert lines[-1] == f"<i>{ATTRIBUTION_LINE}</i>"


def test_gt_score_is_display_only_and_rounded():
    snap = _sample_snapshot(gt_score=59.32)
    verdict = evaluate_snapshot(snap)
    without_score = evaluate_snapshot(_sample_snapshot())
    logged = LoggedCheckResult(1, True, None, None)

    reply = format_verdict_reply(snap, verdict, logged, "Alice")

    assert verdict == without_score
    assert "<b>GT Score (CoinGecko):</b> 59/100" in reply


def test_format_help_message_uses_exact_metric_names_and_no_em_dashes():
    help_text = format_help_message()

    assert "—" not in help_text
    assert "<b>Token Liquidity (Total Reserve):</b>" in help_text
    assert "<b>Token 24h Volume:</b>" in help_text
    assert "<b>Oldest Pool Age:</b>" in help_text
    assert "<b>Top-10 Holders (% Supply):</b>" in help_text
    assert "<b>Mint Authority:</b>" in help_text
    assert "<b>Freeze Authority:</b>" in help_text
    assert "/check (or /c)" in help_text
    assert "/stats (or /s)" in help_text
    assert "/leaderboard (or /lb)" in help_text
    assert "/help (or /h)" in help_text
    assert "</blockquote>\n\n" in help_text


def test_no_em_dashes_across_all_reply_formatters():
    snap = _sample_snapshot(mint_authority="yes")
    verdict = evaluate_snapshot(snap)
    dup_logged = LoggedCheckResult(
        check_id=2,
        is_first_group_call=False,
        original_sharer_name="Alice",
        original_called_at="2026-12-01T00:00:00+00:00",
    )
    verdict_reply = format_verdict_reply(snap, verdict, dup_logged, "Bob")
    assert "—" not in verdict_reply
    assert verdict_reply.splitlines()[-2] == ""

    usage_reply = format_usage_check_message()
    assert "—" not in usage_reply
    assert "/c" in usage_reply

    stats = GroupStats(
        chat_id=-100,
        total_checks=2,
        unique_calls=1,
        by_verdict=(
            VerdictStats("PASS", 1, 1, 0, 0, 12.5, 1, 0, 0, 25.0),
            VerdictStats("CAUTION", 1, 0, 1, 0, None, 0, 0, 1, None),
            VerdictStats("AVOID", 0, 0, 0, 0, None, 0, 0, 0, None),
        ),
        resolved_1h=1,
        pending_1h=1,
        unresolved_1h=0,
        median_1h_pct=12.5,
        resolved_24h=1,
        pending_24h=0,
        unresolved_24h=1,
        median_24h_pct=25.0,
        unresolved_24h_tokens=(
            UnresolvedTokenInfo(
                token_address=snap.address,
                token_symbol="BONK",
                verdict="CAUTION",
                sharer_display_name="Alice",
                created_at="2026-12-01T00:00:00+00:00",
            ),
        ),
    )
    stats_reply = format_stats_reply(stats)
    assert "—" not in stats_reply
    assert "Unique calls: <b>1 call</b>" in stats_reply
    assert "<b>PASS</b> (1 call)" in stats_reply
    assert stats_reply.splitlines()[-2] == ""

    lb = GroupLeaderboard(
        chat_id=-100,
        ranked=(
            UserShillScore(
                user_id=1,
                username="alice",
                display_name="Alice",
                total_calls=3,
                resolved_calls=3,
                pending_calls=0,
                unresolved_calls=0,
                shill_score_pct=42.0,
                unresolved_tokens=(),
            ),
        ),
        unranked=(
            UserShillScore(
                user_id=2,
                username="bob",
                display_name="Bob",
                total_calls=1,
                resolved_calls=0,
                pending_calls=0,
                unresolved_calls=1,
                shill_score_pct=None,
                unresolved_tokens=("BONK (DezX...B263)",),
            ),
        ),
        total_calls=4,
        total_unresolved=1,
    )
    lb_reply = format_leaderboard_reply(lb)
    assert "—" not in lb_reply
    assert "<b>Bob</b>: ShillScore <b>N/A</b> | 1 call" in lb_reply
    assert "Calls: <b>4 calls</b>" in lb_reply
    assert lb_reply.splitlines()[-2] == ""


def test_format_verdict_reply_caption_respects_telegram_caption_limit():
    long_auth = "2Wm8k9AuthorityAddress1111111111111111111111"
    snap = _sample_snapshot(
        name="Extremely Long Solana Token Name " * 5,
        primary_pool_name="LONGTOKEN / SOL (Raydium Concentrated Liquidity)",
        mint_authority=long_auth,
        freeze_authority=long_auth,
        gt_score=59.32,
    )
    verdict = evaluate_snapshot(snap)
    logged = LoggedCheckResult(
        check_id=3,
        is_first_group_call=True,
        original_sharer_name=None,
        original_called_at=None,
    )

    caption = format_verdict_reply(
        snap,
        verdict,
        logged,
        "A Very Long Display Name For Testing",
        max_length=MAX_TELEGRAM_CAPTION_LEN,
    )
    assert len(caption) <= MAX_TELEGRAM_CAPTION_LEN
    assert len(caption) <= 1024
    assert caption.endswith(f"<i>{ATTRIBUTION_LINE}</i>")
