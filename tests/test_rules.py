"""Tests for fixed threshold rules and missing-data handling."""

from shillscore.coingecko import TokenSnapshot
from shillscore.rules import evaluate_snapshot


def _snap(**overrides) -> TokenSnapshot:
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
        mint_authority="no",
        freeze_authority="no",
    )
    defaults.update(overrides)
    return TokenSnapshot(**defaults)


def test_all_pass():
    res = evaluate_snapshot(_snap())
    assert res.verdict == "PASS"
    assert res.missing_count == 0
    assert all(c.status == "PASS" for c in res.checks)
    assert [c.name for c in res.checks] == [
        "Token Liquidity (Total Reserve)",
        "Token 24h Volume",
        "Oldest Pool Age",
        "Top-10 Holders (% Supply)",
        "Mint Authority",
        "Freeze Authority",
    ]


def test_caution_thresholds():
    res = evaluate_snapshot(_snap(liquidity_usd=25_000.0))
    assert res.verdict == "CAUTION"

    res = evaluate_snapshot(_snap(volume_24h_usd=10_000.0))
    assert res.verdict == "CAUTION"

    res = evaluate_snapshot(_snap(pool_age_hours=36.0))
    assert res.verdict == "CAUTION"

    res = evaluate_snapshot(_snap(top10_holders_pct=45.0))
    assert res.verdict == "CAUTION"


def test_avoid_thresholds():
    assert evaluate_snapshot(_snap(liquidity_usd=9_999.0)).verdict == "AVOID"
    assert evaluate_snapshot(_snap(volume_24h_usd=4_999.0)).verdict == "AVOID"
    assert evaluate_snapshot(_snap(pool_age_hours=12.0)).verdict == "AVOID"
    assert evaluate_snapshot(_snap(top10_holders_pct=55.0)).verdict == "AVOID"


def test_missing_data_never_counts_as_pass():
    # Even if 3 metrics pass, 1 missing metric must NOT return PASS
    for field in ("liquidity_usd", "volume_24h_usd", "pool_age_hours", "top10_holders_pct"):
        res = evaluate_snapshot(_snap(**{field: None}))
        assert res.verdict != "PASS"
        assert res.verdict == "CAUTION"
        assert res.missing_count == 1
        assert any("missing data" in r.lower() for r in res.reasons)


def test_all_missing_or_not_found_is_avoid():
    res_all_none = evaluate_snapshot(
        _snap(
            liquidity_usd=None,
            volume_24h_usd=None,
            pool_age_hours=None,
            top10_holders_pct=None,
        )
    )
    assert res_all_none.verdict == "AVOID"
    assert res_all_none.missing_count == 4

    res_not_found = evaluate_snapshot(TokenSnapshot(address="1" * 32, found=False))
    assert res_not_found.verdict == "AVOID"


def test_active_mint_or_freeze_authority_caps_at_caution():
    res_mint = evaluate_snapshot(_snap(mint_authority="yes"))
    assert res_mint.verdict == "CAUTION"
    assert any("Mint Authority" in r and "active" in r for r in res_mint.reasons)
    assert all("—" not in r for r in res_mint.reasons)

    res_freeze = evaluate_snapshot(_snap(freeze_authority="2Wm8k9AuthorityAddress1111111111111111111111"))
    assert res_freeze.verdict == "CAUTION"
    assert any("Freeze Authority" in r and "active" in r for r in res_freeze.reasons)
    assert all("—" not in r for r in res_freeze.reasons)

    # Active authority must NOT upgrade an AVOID metric to CAUTION
    res_avoid = evaluate_snapshot(_snap(liquidity_usd=500.0, mint_authority="yes"))
    assert res_avoid.verdict == "AVOID"


def test_unknown_authority_never_counts_as_pass():
    for val in (None, "unknown", ""):
        res_mint = evaluate_snapshot(_snap(mint_authority=val))
        assert res_mint.verdict == "CAUTION"
        assert res_mint.verdict != "PASS"

        res_freeze = evaluate_snapshot(_snap(freeze_authority=val))
        assert res_freeze.verdict == "CAUTION"
        assert res_freeze.verdict != "PASS"
