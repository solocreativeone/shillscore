"""Telegram message formatters for verdicts, /stats, and ShillScore /leaderboard."""

from __future__ import annotations

from shillscore.coingecko import TokenSnapshot
from shillscore.db import (
    MIN_RANKED_RESOLVED_CALLS,
    GroupLeaderboard,
    GroupStats,
    LoggedCheckResult,
    UserShillScore,
)
from shillscore.rules import (
    LIQUIDITY_CAUTION_MIN_USD,
    LIQUIDITY_PASS_MIN_USD,
    POOL_AGE_CAUTION_MIN_HOURS,
    POOL_AGE_PASS_MIN_HOURS,
    TOP10_HOLDERS_CAUTION_MAX_PCT,
    TOP10_HOLDERS_PASS_MAX_PCT,
    VOLUME_24H_CAUTION_MIN_USD,
    VOLUME_24H_PASS_MIN_USD,
    VerdictResult,
)

ATTRIBUTION_LINE = "Data by CoinGecko API"


def _fmt_price(price: float | None) -> str:
    if price is None:
        return "Unavailable"
    if price >= 1.0:
        return f"${price:,.4f}"
    if price >= 0.0001:
        return f"${price:.6f}"
    return f"${price:.10f}".rstrip("0").rstrip(".")


def _fmt_return(pct: float | None) -> str:
    if pct is None:
        return "N/A"
    sign = "+" if pct >= 0 else ""
    return f"{sign}{pct:.1f}%"


def format_help_message() -> str:
    """Return help and rules overview."""
    return (
        "ShillScore — Solana Token Checker & Group ShillScore Bot\n\n"
        "Commands:\n"
        "/check <solana_address> — Check a Solana token\n"
        "/stats — View this group's verdict & 1h/24h recheck stats\n"
        "/leaderboard — View this group's ShillScore rankings\n"
        "/help — Show this help message\n\n"
        "In groups (with BotFather privacy mode disabled), just paste a Solana token address "
        "and I will reply automatically.\n\n"
        "Fixed Rules (missing data never counts as PASS):\n"
        f"- Liquidity: PASS >= ${LIQUIDITY_PASS_MIN_USD:,.0f} | CAUTION >= ${LIQUIDITY_CAUTION_MIN_USD:,.0f} | AVOID < ${LIQUIDITY_CAUTION_MIN_USD:,.0f}\n"
        f"- 24h Volume: PASS >= ${VOLUME_24H_PASS_MIN_USD:,.0f} | CAUTION >= ${VOLUME_24H_CAUTION_MIN_USD:,.0f} | AVOID < ${VOLUME_24H_CAUTION_MIN_USD:,.0f}\n"
        f"- Pool Age: PASS >= {POOL_AGE_PASS_MIN_HOURS:.0f}h | CAUTION >= {POOL_AGE_CAUTION_MIN_HOURS:.0f}h | AVOID < {POOL_AGE_CAUTION_MIN_HOURS:.0f}h\n"
        f"- Top-10 Holders: PASS <= {TOP10_HOLDERS_PASS_MAX_PCT:.0f}% | CAUTION <= {TOP10_HOLDERS_CAUTION_MAX_PCT:.0f}% | AVOID > {TOP10_HOLDERS_CAUTION_MAX_PCT:.0f}%\n\n"
        f"{ATTRIBUTION_LINE}"
    )


def format_verdict_reply(
    snapshot: TokenSnapshot,
    verdict_result: VerdictResult,
    logged: LoggedCheckResult,
    sharer_name: str,
) -> str:
    """Format a token verdict reply with reasons, entry price, and call status."""
    title_parts = []
    if snapshot.symbol:
        title_parts.append(snapshot.symbol)
    if snapshot.name and snapshot.name != snapshot.symbol:
        title_parts.append(f"({snapshot.name})")
    token_label = " ".join(title_parts) if title_parts else "Unknown Token"

    lines = [
        f"Verdict: {verdict_result.verdict} — {token_label}",
        f"Address: {snapshot.address}",
        f"Entry Price: {_fmt_price(snapshot.price_usd)}",
    ]

    if snapshot.primary_pool_name:
        lines.append(f"Primary Pool: {snapshot.primary_pool_name}")
    if snapshot.holders_count is not None:
        lines.append(f"Holders: {snapshot.holders_count:,}")

    lines.append("")
    lines.append("Reasons:")
    for reason in verdict_result.reasons:
        lines.append(f"- {reason}")

    lines.append("")
    if logged.is_first_group_call:
        lines.append(f"Call recorded for {sharer_name} (1h & 24h rechecks scheduled).")
    else:
        orig = logged.original_sharer_name or "another user"
        lines.append(
            f"Already called in this group by {orig} — not counted as a new ShillScore call."
        )

    lines.append(ATTRIBUTION_LINE)
    return "\n".join(lines)


def format_stats_reply(stats: GroupStats) -> str:
    """Format per-group /stats reply including verdict buckets and unresolved tokens."""
    if stats.total_checks == 0:
        return (
            "Group Stats\n\n"
            "No token checks logged in this group yet.\n"
            f"Post a Solana token address or run /check <address>.\n\n{ATTRIBUTION_LINE}"
        )

    lines = [
        "Group Stats (This Group)",
        f"Total checks: {stats.total_checks} | Unique token calls: {stats.unique_calls}",
        "",
        "Overall Rechecks:",
        (
            f"- 1h: {stats.resolved_1h} resolved (median {_fmt_return(stats.median_1h_pct)}), "
            f"{stats.pending_1h} pending, {stats.unresolved_1h} unresolved"
        ),
        (
            f"- 24h: {stats.resolved_24h} resolved (median {_fmt_return(stats.median_24h_pct)}), "
            f"{stats.pending_24h} pending, {stats.unresolved_24h} unresolved"
        ),
        "",
        "By Verdict:",
    ]

    for vs in stats.by_verdict:
        lines.append(
            f"- {vs.verdict} ({vs.count}): "
            f"1h median {_fmt_return(vs.median_1h_pct)} ({vs.resolved_1h} res/{vs.pending_1h} pend/{vs.unresolved_1h} unres) | "
            f"24h median {_fmt_return(vs.median_24h_pct)} ({vs.resolved_24h} res/{vs.pending_24h} pend/{vs.unresolved_24h} unres)"
        )

    if stats.unresolved_24h_tokens:
        lines.append("")
        lines.append(f"Unresolved 24h Tokens ({len(stats.unresolved_24h_tokens)}):")
        for tok in stats.unresolved_24h_tokens[:10]:
            lines.append(f"- {tok.label} [{tok.verdict}] shared by {tok.sharer_display_name}")
        if len(stats.unresolved_24h_tokens) > 10:
            lines.append(f"- ...and {len(stats.unresolved_24h_tokens) - 10} more unresolved")

    lines.append("")
    lines.append(ATTRIBUTION_LINE)
    return "\n".join(lines)


def _format_user_call_summary(user: UserShillScore) -> list[str]:
    counts = (
        f"{user.total_calls} calls "
        f"({user.resolved_calls} resolved, {user.pending_calls} pending, {user.unresolved_calls} unresolved)"
    )
    score_str = _fmt_return(user.shill_score_pct)
    out = [f"{user.display_name} — ShillScore: {score_str} | {counts}"]
    if user.unresolved_tokens:
        out.append(f"   Unresolved 24h: {', '.join(user.unresolved_tokens)}")
    return out


def format_leaderboard_reply(leaderboard: GroupLeaderboard) -> str:
    """Format per-group ShillScore /leaderboard reply."""
    if leaderboard.total_calls == 0:
        return (
            "ShillScore Leaderboard (This Group)\n\n"
            "No first-share token calls recorded in this group yet.\n"
            "ShillScore = median 24h price return of a user's first-share calls "
            f"(min {MIN_RANKED_RESOLVED_CALLS} resolved calls to rank).\n\n"
            f"{ATTRIBUTION_LINE}"
        )

    lines = [
        "ShillScore Leaderboard (This Group)",
        (
            "ShillScore = median 24h price return of first-share calls "
            f"(min {MIN_RANKED_RESOLVED_CALLS} resolved calls to rank)."
        ),
        "",
    ]

    if leaderboard.ranked:
        lines.append("Ranked:")
        for idx, user in enumerate(leaderboard.ranked, start=1):
            summary_lines = _format_user_call_summary(user)
            lines.append(f"#{idx} {summary_lines[0]}")
            for extra in summary_lines[1:]:
                lines.append(extra)
    else:
        lines.append(
            f"Ranked: None yet (need at least {MIN_RANKED_RESOLVED_CALLS} resolved 24h calls)."
        )

    if leaderboard.unranked:
        lines.append("")
        lines.append(f"Unranked (< {MIN_RANKED_RESOLVED_CALLS} resolved 24h calls):")
        for user in leaderboard.unranked:
            for sline in _format_user_call_summary(user):
                lines.append(f"- {sline}")

    lines.append("")
    lines.append(f"Total group calls: {leaderboard.total_calls} | Unresolved 24h: {leaderboard.total_unresolved}")
    lines.append(ATTRIBUTION_LINE)
    return "\n".join(lines)
