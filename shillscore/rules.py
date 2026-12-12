"""Fixed threshold evaluation rules for Solana token safety verdicts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from shillscore.coingecko import TokenSnapshot

Verdict = Literal["PASS", "CAUTION", "AVOID"]
MetricStatus = Literal["PASS", "CAUTION", "AVOID", "MISSING"]

# Fixed thresholds (documented in README.md)
LIQUIDITY_PASS_MIN_USD = 50_000.0
LIQUIDITY_CAUTION_MIN_USD = 10_000.0

VOLUME_24H_PASS_MIN_USD = 25_000.0
VOLUME_24H_CAUTION_MIN_USD = 5_000.0

POOL_AGE_PASS_MIN_HOURS = 72.0
POOL_AGE_CAUTION_MIN_HOURS = 24.0

TOP10_HOLDERS_PASS_MAX_PCT = 30.0
TOP10_HOLDERS_CAUTION_MAX_PCT = 50.0


@dataclass(frozen=True)
class MetricCheck:
    """Result of evaluating a single threshold rule."""

    name: str
    status: MetricStatus
    value: float | None
    reason: str


@dataclass(frozen=True)
class VerdictResult:
    """Overall verdict and per-metric reasons for a token snapshot."""

    verdict: Verdict
    checks: tuple[MetricCheck, ...]
    reasons: tuple[str, ...]
    missing_count: int


def _fmt_usd(value: float) -> str:
    if value >= 1_000:
        return f"${value:,.0f}"
    return f"${value:,.2f}"


def _fmt_hours(hours: float) -> str:
    if hours >= 48:
        return f"{hours / 24:.1f}d ({hours:.1f}h)"
    return f"{hours:.1f}h"


def _fmt_pct(value: float) -> str:
    return f"{value:.1f}%"


def _eval_min_threshold(
    name: str,
    value: float | None,
    pass_min: float,
    caution_min: float,
    formatter,
) -> MetricCheck:
    """Evaluate a higher-is-better metric against fixed PASS and CAUTION minimums."""
    if value is None:
        return MetricCheck(
            name=name,
            status="MISSING",
            value=None,
            reason=f"{name}: missing data (cannot count as PASS)",
        )
    if value >= pass_min:
        return MetricCheck(
            name=name,
            status="PASS",
            value=value,
            reason=f"{name}: {formatter(value)} (>= {formatter(pass_min)})",
        )
    if value >= caution_min:
        return MetricCheck(
            name=name,
            status="CAUTION",
            value=value,
            reason=(
                f"{name}: {formatter(value)} "
                f"(below {formatter(pass_min)} PASS, >= {formatter(caution_min)})"
            ),
        )
    return MetricCheck(
        name=name,
        status="AVOID",
        value=value,
        reason=f"{name}: {formatter(value)} (below {formatter(caution_min)} minimum)",
    )


def _eval_max_threshold(
    name: str,
    value: float | None,
    pass_max: float,
    caution_max: float,
    formatter,
) -> MetricCheck:
    """Evaluate a lower-is-better metric against fixed PASS and CAUTION maximums."""
    if value is None:
        return MetricCheck(
            name=name,
            status="MISSING",
            value=None,
            reason=f"{name}: missing data (cannot count as PASS)",
        )
    if value <= pass_max:
        return MetricCheck(
            name=name,
            status="PASS",
            value=value,
            reason=f"{name}: {formatter(value)} (<= {formatter(pass_max)})",
        )
    if value <= caution_max:
        return MetricCheck(
            name=name,
            status="CAUTION",
            value=value,
            reason=(
                f"{name}: {formatter(value)} "
                f"(above {formatter(pass_max)} PASS, <= {formatter(caution_max)})"
            ),
        )
    return MetricCheck(
        name=name,
        status="AVOID",
        value=value,
        reason=f"{name}: {formatter(value)} (above {formatter(caution_max)} limit)",
    )


def _eval_authority(name: str, value: str | None) -> MetricCheck:
    """Evaluate Solana mint/freeze authority status.

    Revoked ('no') -> PASS.
    Active ('yes' or authority address) -> CAUTION (caps verdict at CAUTION).
    Unknown / null / missing -> MISSING (unknown never counts as PASS).
    """
    if value is None:
        return MetricCheck(
            name=name,
            status="MISSING",
            value=None,
            reason=f"{name}: unknown/missing data (cannot count as PASS)",
        )

    cleaned = value.strip()
    lowered = cleaned.lower()
    if not cleaned or lowered in {"unknown", "null", "n/a", "na"}:
        return MetricCheck(
            name=name,
            status="MISSING",
            value=None,
            reason=f"{name}: unknown (cannot count as PASS)",
        )
    if lowered in {"no", "false", "revoked", "disabled"}:
        return MetricCheck(
            name=name,
            status="PASS",
            value=0.0,
            reason=f"{name}: revoked (no)",
        )
    detail = "yes" if lowered in {"yes", "true", "active", "enabled"} else cleaned
    return MetricCheck(
        name=name,
        status="CAUTION",
        value=1.0,
        reason=f"{name}: active ({detail}) — capped at CAUTION",
    )


def evaluate_snapshot(snapshot: TokenSnapshot) -> VerdictResult:
    """Evaluate a TokenSnapshot into PASS, CAUTION, or AVOID with explicit reasons."""
    market_checks = (
        _eval_min_threshold(
            "Token Liquidity (Total Reserve)",
            snapshot.liquidity_usd,
            LIQUIDITY_PASS_MIN_USD,
            LIQUIDITY_CAUTION_MIN_USD,
            _fmt_usd,
        ),
        _eval_min_threshold(
            "Token 24h Volume",
            snapshot.volume_24h_usd,
            VOLUME_24H_PASS_MIN_USD,
            VOLUME_24H_CAUTION_MIN_USD,
            _fmt_usd,
        ),
        _eval_min_threshold(
            "Oldest Pool Age",
            snapshot.pool_age_hours,
            POOL_AGE_PASS_MIN_HOURS,
            POOL_AGE_CAUTION_MIN_HOURS,
            _fmt_hours,
        ),
        _eval_max_threshold(
            "Top-10 Holders (% Supply)",
            snapshot.top10_holders_pct,
            TOP10_HOLDERS_PASS_MAX_PCT,
            TOP10_HOLDERS_CAUTION_MAX_PCT,
            _fmt_pct,
        ),
    )
    authority_checks = (
        _eval_authority("Mint Authority", snapshot.mint_authority),
        _eval_authority("Freeze Authority", snapshot.freeze_authority),
    )
    checks = (*market_checks, *authority_checks)

    missing_count = sum(1 for c in checks if c.status == "MISSING")
    market_missing_count = sum(1 for c in market_checks if c.status == "MISSING")
    statuses = {c.status for c in checks}

    if not snapshot.found:
        reasons = (
            "Token not found on CoinGecko Solana Onchain API.",
            *(c.reason for c in checks),
        )
        return VerdictResult(
            verdict="AVOID",
            checks=checks,
            reasons=reasons,
            missing_count=missing_count,
        )

    if "AVOID" in statuses or market_missing_count == len(market_checks):
        verdict: Verdict = "AVOID"
    elif "CAUTION" in statuses or missing_count > 0:
        verdict = "CAUTION"
    else:
        verdict = "PASS"

    reasons_list = [f"[{c.status}] {c.reason}" for c in checks]
    if missing_count > 0 and verdict != "AVOID":
        reasons_list.append("Incomplete data: missing or unknown metrics prevent a PASS verdict.")
    elif market_missing_count == len(market_checks):
        reasons_list.append("All four market/holder safety metrics are missing.")

    return VerdictResult(
        verdict=verdict,
        checks=checks,
        reasons=tuple(reasons_list),
        missing_count=missing_count,
    )
