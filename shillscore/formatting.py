"""Telegram HTML message formatters and inline keyboards for ShillScore."""

from __future__ import annotations

import html

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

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
    MetricStatus,
    Verdict,
    VerdictResult,
)

ATTRIBUTION_LINE = "Data by CoinGecko API"
MAX_TELEGRAM_MESSAGE_LEN = 3900
MAX_TELEGRAM_CAPTION_LEN = 1000

_VERDICT_BADGE: dict[Verdict, str] = {
    "PASS": "🟢",
    "CAUTION": "🟡",
    "AVOID": "🔴",
}

_STATUS_ICON: dict[MetricStatus, str] = {
    "PASS": "✅",
    "CAUTION": "⚠️",
    "AVOID": "⛔",
    "MISSING": "❔",
}

_RANK_MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def _esc(value: object) -> str:
    return html.escape(str(value), quote=False)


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


def _fmt_calls(count: int) -> str:
    return f"{count} call" if count == 1 else f"{count} calls"


def _truncate_html_lines(
    lines: list[str],
    footer: str,
    *,
    max_length: int = MAX_TELEGRAM_MESSAGE_LEN,
) -> str:
    """Join lines while guaranteeing the message fits under Telegram's limit."""
    full = "\n".join([*lines, footer])
    if len(full) <= max_length:
        return full

    trunc_note = "<i>…truncated to fit Telegram limit</i>"
    kept: list[str] = []
    budget = max(0, max_length - len(footer) - len(trunc_note) - 2)
    total = 0
    for line in lines:
        add_len = len(line) + 1
        if total + add_len > budget:
            kept.append(trunc_note)
            break
        kept.append(line)
        total += add_len
    kept.append(footer)
    return "\n".join(kept)


def build_token_keyboard(token_address: str) -> InlineKeyboardMarkup:
    """Build quick explorer/chart link buttons for a Solana token."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "🦎 GeckoTerminal",
                    url=f"https://www.geckoterminal.com/solana/tokens/{token_address}",
                ),
                InlineKeyboardButton(
                    "🔍 Solscan",
                    url=f"https://solscan.io/token/{token_address}",
                ),
                InlineKeyboardButton(
                    "🦅 DexScreener",
                    url=f"https://dexscreener.com/solana/{token_address}",
                ),
            ]
        ]
    )


def build_stats_keyboard() -> InlineKeyboardMarkup:
    """Build inline refresh and switch-to-leaderboard buttons for /stats."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="view:stats"),
                InlineKeyboardButton("🏆 ShillScore", callback_data="view:leaderboard"),
            ]
        ]
    )


def build_leaderboard_keyboard() -> InlineKeyboardMarkup:
    """Build inline refresh and switch-to-stats buttons for /leaderboard."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="view:leaderboard"),
                InlineKeyboardButton("📊 Group Stats", callback_data="view:stats"),
            ]
        ]
    )


def build_help_keyboard() -> InlineKeyboardMarkup:
    """Build quick navigation buttons for /start and /help."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📊 Group Stats", callback_data="view:stats"),
                InlineKeyboardButton("🏆 ShillScore", callback_data="view:leaderboard"),
            ]
        ]
    )


def format_help_message() -> str:
    """Return mobile-friendly HTML help and rules overview."""
    return (
        "🛡️ <b>ShillScore</b>\n"
        "<i>Solana token risk snapshots &amp; group call tracking</i>\n\n"
        "<b>How to Use</b>\n"
        "Paste any Solana token address or DEX link in chat, or run:\n"
        "• /check (or /c) <code>&lt;address&gt;</code>: Scan a token\n"
        "• /stats (or /s): Group verdicts &amp; 1h/24h outcomes\n"
        "• /leaderboard (or /lb): Group <b>ShillScore</b> rankings\n"
        "• /help (or /h): Show this guide\n\n"
        "<i>In groups, each person can submit 5 token checks per UTC day. Reposts count toward this limit; up to 3 addresses are checked per message.</i>\n\n"
        "<b>Verdict Rules</b>\n"
        "🟢 PASS  •  🟡 CAUTION  •  🔴 AVOID\n"
        "<i>PASS means the listed checks met their thresholds in available data. It is not a safety guarantee or contract audit.</i>\n"
        "<blockquote>"
        f"• <b>Token Liquidity (Total Reserve):</b> 🟢 ≥${LIQUIDITY_PASS_MIN_USD / 1000:.0f}k | 🟡 ≥${LIQUIDITY_CAUTION_MIN_USD / 1000:.0f}k | 🔴 &lt;${LIQUIDITY_CAUTION_MIN_USD / 1000:.0f}k\n"
        f"• <b>Token 24h Volume:</b> 🟢 ≥${VOLUME_24H_PASS_MIN_USD / 1000:.0f}k | 🟡 ≥${VOLUME_24H_CAUTION_MIN_USD / 1000:.0f}k | 🔴 &lt;${VOLUME_24H_CAUTION_MIN_USD / 1000:.0f}k\n"
        f"• <b>Oldest Pool Age:</b> 🟢 ≥{POOL_AGE_PASS_MIN_HOURS:.0f}h | 🟡 ≥{POOL_AGE_CAUTION_MIN_HOURS:.0f}h | 🔴 &lt;{POOL_AGE_CAUTION_MIN_HOURS:.0f}h\n"
        f"• <b>Top-10 Holders (% Supply):</b> 🟢 ≤{TOP10_HOLDERS_PASS_MAX_PCT:.0f}% | 🟡 ≤{TOP10_HOLDERS_CAUTION_MAX_PCT:.0f}% | 🔴 &gt;{TOP10_HOLDERS_CAUTION_MAX_PCT:.0f}%\n"
        "• <b>Mint Authority:</b> 🟢 revoked | 🟡 active / unknown\n"
        "• <b>Freeze Authority:</b> 🟢 revoked | 🟡 active / unknown"
        "</blockquote>\n\n"
        "🏆 <b>ShillScore</b> = median 24h return of first-share calls in this group "
        f"<i>(min {MIN_RANKED_RESOLVED_CALLS} resolved calls to rank)</i>.\n\n"
        f"<i>{ATTRIBUTION_LINE}</i>"
    )


def format_usage_check_message() -> str:
    """Return /check and /c usage prompt."""
    return (
        "Usage: <code>/check &lt;solana_token_address&gt;</code> (or <code>/c &lt;address&gt;</code>)\n"
        "Example: <code>/check DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263</code>\n\n"
        f"<i>{ATTRIBUTION_LINE}</i>"
    )


def format_verdict_reply(
    snapshot: TokenSnapshot,
    verdict_result: VerdictResult,
    logged: LoggedCheckResult,
    sharer_name: str,
    *,
    max_length: int = MAX_TELEGRAM_MESSAGE_LEN,
) -> str:
    """Format a compact, scannable HTML token verdict reply."""
    badge = _VERDICT_BADGE.get(verdict_result.verdict, "⚪")
    title_parts = []
    if snapshot.symbol:
        title_parts.append(f"<b>{_esc(snapshot.symbol)}</b>")
    if snapshot.name and snapshot.name != snapshot.symbol:
        title_parts.append(f"({_esc(snapshot.name)})")
    token_label = " ".join(title_parts) if title_parts else "<b>Unknown Token</b>"

    meta_parts = [f"💵 Entry: <b>{_esc(_fmt_price(snapshot.price_usd))}</b>"]
    if snapshot.holders_count is not None:
        meta_parts.append(f"👥 Holders: <b>{snapshot.holders_count:,}</b>")

    lines = [
        f"{badge} <b>Verdict: {verdict_result.verdict}</b> - {token_label}",
        f"<code>{_esc(snapshot.address)}</code>",
        " • ".join(meta_parts),
    ]
    if snapshot.primary_pool_name:
        lines.append(f"🏊 Primary Pool: <b>{_esc(snapshot.primary_pool_name)}</b>")

    lines.extend([
        "",
        "<i>Risk snapshot from available CoinGecko data and fixed thresholds; not a safety guarantee or contract audit.</i>",
        "",
        "<b>Safety Checks</b>",
    ])

    if not snapshot.found:
        lines.append("⛔ Token not found on CoinGecko Solana Onchain API.")

    for check in verdict_result.checks:
        icon = _STATUS_ICON.get(check.status, "•")
        if ": " in check.reason:
            label, detail = check.reason.split(": ", 1)
            lines.append(f"{icon} <b>{_esc(label)}:</b> {_esc(detail)}")
        else:
            lines.append(f"{icon} {_esc(check.reason)}")

    if snapshot.gt_score is not None:
        lines.append(f"ℹ️ <b>GT Score (CoinGecko):</b> {round(snapshot.gt_score)}/100")

    if verdict_result.missing_count > 0 and verdict_result.verdict != "AVOID":
        lines.append("<i>⚠️ Incomplete data: missing or unknown metrics prevent a PASS verdict.</i>")

    lines.append("")
    if logged.is_first_group_call:
        lines.append(
            f"📌 <b>First group call</b> by <b>{_esc(sharer_name)}</b> "
            "(rechecking at 1h &amp; 24h)"
        )
    else:
        orig = _esc(logged.original_sharer_name or "another user")
        lines.append(
            f"ℹ️ Already called in this group by <b>{orig}</b>, "
            "not counted as a new ShillScore call"
        )

    lines.append("")
    return _truncate_html_lines(lines, f"<i>{ATTRIBUTION_LINE}</i>", max_length=max_length)


def format_stats_reply(stats: GroupStats) -> str:
    """Format per-group /stats reply including verdict buckets and unresolved tokens."""
    if stats.total_checks == 0:
        return (
            "📊 <b>Group Stats (This Group)</b>\n\n"
            "No token checks logged in this group yet.\n"
            "Paste a Solana token address or run <code>/check &lt;address&gt;</code> (or <code>/c</code>).\n\n"
            f"<i>{ATTRIBUTION_LINE}</i>"
        )

    lines = [
        "📊 <b>Group Stats (This Group)</b>",
        f"Checks: <b>{stats.total_checks}</b>  •  Unique calls: <b>{_esc(_fmt_calls(stats.unique_calls))}</b>",
        "",
        "<b>⏱ Recheck Outcomes</b>",
        "<i>A 0.0% return means no price movement was observed. Very illiquid tokens may have no trades, so this does not mean the token is safe.</i>",
        (
            f"• <b>1h:</b> {stats.resolved_1h} resolved (median <b>{_esc(_fmt_return(stats.median_1h_pct))}</b>) "
            f"• {stats.pending_1h} pending • {stats.unresolved_1h} unresolved"
        ),
        (
            f"• <b>24h:</b> {stats.resolved_24h} resolved (median <b>{_esc(_fmt_return(stats.median_24h_pct))}</b>) "
            f"• {stats.pending_24h} pending • {stats.unresolved_24h} unresolved"
        ),
        "",
        "<b>🏷 Breakdown by Verdict</b>",
    ]

    for vs in stats.by_verdict:
        badge = _VERDICT_BADGE.get(vs.verdict, "•")  # type: ignore[arg-type]
        lines.append(f"{badge} <b>{vs.verdict}</b> ({_esc(_fmt_calls(vs.count))})")
        lines.append(
            f"   1h: <b>{_esc(_fmt_return(vs.median_1h_pct))}</b> "
            f"({vs.resolved_1h} res, {vs.pending_1h} pend, {vs.unresolved_1h} unres)"
        )
        lines.append(
            f"   24h: <b>{_esc(_fmt_return(vs.median_24h_pct))}</b> "
            f"({vs.resolved_24h} res, {vs.pending_24h} pend, {vs.unresolved_24h} unres)"
        )

    if stats.unresolved_24h_tokens:
        lines.append("")
        lines.append(f"<b>⚠️ Unresolved 24h Tokens ({len(stats.unresolved_24h_tokens)})</b>")
        for tok in stats.unresolved_24h_tokens[:10]:
            lines.append(
                f"• <code>{_esc(tok.label)}</code> [{_esc(tok.verdict)}], by {_esc(tok.sharer_display_name)}"
            )
        if len(stats.unresolved_24h_tokens) > 10:
            lines.append(f"• <i>…and {len(stats.unresolved_24h_tokens) - 10} more unresolved</i>")

    lines.append("")
    return _truncate_html_lines(lines, f"<i>{ATTRIBUTION_LINE}</i>")


def _format_user_call_summary(user: UserShillScore) -> list[str]:
    counts = (
        f"{_esc(_fmt_calls(user.total_calls))} "
        f"({user.resolved_calls} res, {user.pending_calls} pend, {user.unresolved_calls} unres)"
    )
    score_str = _esc(_fmt_return(user.shill_score_pct))
    out = [f"<b>{_esc(user.display_name)}</b>: ShillScore <b>{score_str}</b> | {counts}"]
    if user.unresolved_tokens:
        joined = ", ".join(_esc(t) for t in user.unresolved_tokens[:5])
        extra = f" (+{len(user.unresolved_tokens) - 5} more)" if len(user.unresolved_tokens) > 5 else ""
        out.append(f"   <i>⚠️ Unresolved 24h: {joined}{extra}</i>")
    return out


def format_leaderboard_reply(leaderboard: GroupLeaderboard) -> str:
    """Format per-group ShillScore /leaderboard reply."""
    if leaderboard.total_calls == 0:
        return (
            "🏆 <b>ShillScore Leaderboard (This Group)</b>\n\n"
            "No first-share token calls recorded in this group yet.\n"
            "<i>ShillScore = median 24h price return of first-share calls "
            f"(min {MIN_RANKED_RESOLVED_CALLS} resolved calls to rank). A 0.0% return means no price movement was observed, not that a token is safe.</i>\n\n"
            f"<i>{ATTRIBUTION_LINE}</i>"
        )

    lines = [
        "🏆 <b>ShillScore Leaderboard (This Group)</b>",
        (
            "<i>ShillScore = median 24h price return of first-share calls "
            f"(min {MIN_RANKED_RESOLVED_CALLS} resolved calls to rank). A 0.0% return means no price movement was observed, not that a token is safe.</i>"
        ),
        "",
    ]

    if leaderboard.ranked:
        lines.append("<b>Ranked</b>")
        for idx, user in enumerate(leaderboard.ranked, start=1):
            prefix = _RANK_MEDALS.get(idx, f"#{idx}")
            summary_lines = _format_user_call_summary(user)
            lines.append(f"{prefix} {summary_lines[0]}")
            for extra in summary_lines[1:]:
                lines.append(extra)
    else:
        lines.append(
            f"<b>Ranked:</b> None yet <i>(need at least {MIN_RANKED_RESOLVED_CALLS} resolved 24h calls)</i>."
        )

    if leaderboard.unranked:
        lines.append("")
        lines.append(f"<b>Unranked (&lt; {MIN_RANKED_RESOLVED_CALLS} resolved 24h calls)</b>")
        for user in leaderboard.unranked[:15]:
            for sline in _format_user_call_summary(user):
                lines.append(f"• {sline}")
        if len(leaderboard.unranked) > 15:
            lines.append(f"• <i>…and {len(leaderboard.unranked) - 15} more unranked callers</i>")

    lines.append("")
    lines.append(
        f"Calls: <b>{_esc(_fmt_calls(leaderboard.total_calls))}</b> • Unresolved 24h: <b>{leaderboard.total_unresolved}</b>"
    )
    lines.append("")
    return _truncate_html_lines(lines, f"<i>{ATTRIBUTION_LINE}</i>")
