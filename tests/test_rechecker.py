"""Tests for the background RecheckRunner."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from shillscore.coingecko import CoinGeckoClient
from shillscore.db import Database
from shillscore.rechecker import RecheckRunner


def test_rechecker_resolves_and_caches_prices(tmp_path):
    db = Database(str(tmp_path / "recheck.db"))
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)

    # Log same token in two different groups to verify per-pass price caching
    c1 = db.log_token_check(
        chat_id=-1,
        chat_type="group",
        message_id=1,
        sharer_user_id=10,
        sharer_username="alice",
        sharer_display_name="Alice",
        token_address="TokAAA1111111111111111111111111111111111111",
        token_symbol="AAA",
        token_name="Token AAA",
        verdict="PASS",
        reasons=["ok"],
        liquidity_usd=100_000.0,
        volume_24h_usd=50_000.0,
        pool_age_hours=100.0,
        top10_holders_pct=20.0,
        entry_price_usd=2.0,
        created_at=t0,
    )
    c2 = db.log_token_check(
        chat_id=-2,
        chat_type="group",
        message_id=2,
        sharer_user_id=20,
        sharer_username="bob",
        sharer_display_name="Bob",
        token_address="TokAAA1111111111111111111111111111111111111",
        token_symbol="AAA",
        token_name="Token AAA",
        verdict="PASS",
        reasons=["ok"],
        liquidity_usd=100_000.0,
        volume_24h_usd=50_000.0,
        pool_age_hours=100.0,
        top10_holders_pct=20.0,
        entry_price_usd=2.0,
        created_at=t0,
    )
    # Token with missing entry price -> becomes unresolved at due time without API call
    c3 = db.log_token_check(
        chat_id=-1,
        chat_type="group",
        message_id=3,
        sharer_user_id=10,
        sharer_username="alice",
        sharer_display_name="Alice",
        token_address="TokBBB1111111111111111111111111111111111111",
        token_symbol="BBB",
        token_name="Token BBB",
        verdict="AVOID",
        reasons=["missing"],
        liquidity_usd=None,
        volume_24h_usd=None,
        pool_age_hours=None,
        top10_holders_pct=None,
        entry_price_usd=None,
        created_at=t0,
    )

    api_calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        api_calls.append(request.url.path)
        return httpx.Response(200, json={"data": {"attributes": {"price_usd": "3.0"}}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
            cg = CoinGeckoClient("test-key", client=http_client)
            runner = RecheckRunner(db, cg, poll_seconds=1)
            return await runner.run_once(now=t0 + timedelta(hours=1, minutes=5))

    processed = asyncio.run(run())
    assert processed == 3
    # Only 1 CoinGecko request because TokAAA was cached and TokBBB had no entry price
    assert len(api_calls) == 1

    s1 = db.get_group_stats(-1)
    assert s1.resolved_1h == 1
    assert s1.unresolved_1h == 1
    assert s1.median_1h_pct == pytest.approx(50.0)

    s2 = db.get_group_stats(-2)
    assert s2.resolved_1h == 1
    assert s2.median_1h_pct == pytest.approx(50.0)
    assert c1.check_id != c2.check_id != c3.check_id
    db.close()


def test_rechecker_retries_http_failures_and_logs_safe_reason(tmp_path, caplog):
    db = Database(str(tmp_path / "recheck-retries.db"))
    created = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    logged = db.log_token_check(
        chat_id=-1,
        chat_type="group",
        message_id=1,
        sharer_user_id=10,
        sharer_username="alice",
        sharer_display_name="Alice",
        token_address="TokAAA1111111111111111111111111111111111111",
        token_symbol="AAA",
        token_name="Token AAA",
        verdict="PASS",
        reasons=["ok"],
        liquidity_usd=100_000.0,
        volume_24h_usd=50_000.0,
        pool_age_hours=100.0,
        top10_holders_pct=20.0,
        entry_price_usd=2.0,
        created_at=created,
    )

    class FailingPriceClient:
        calls = 0

        async def get_token_price_usd_with_error(self, token_address):
            self.calls += 1
            return None, "HTTP 503"

    client = FailingPriceClient()
    runner = RecheckRunner(db, client)  # type: ignore[arg-type]
    due = created + timedelta(hours=1)
    caplog.set_level(logging.WARNING, logger="shillscore.rechecker")

    async def run():
        assert await runner.run_once(now=due) == 1
        assert await runner.run_once(now=due + timedelta(minutes=9)) == 0
        assert await runner.run_once(now=due + timedelta(minutes=10)) == 1
        for minute in range(20, 181, 10):
            assert await runner.run_once(now=due + timedelta(minutes=minute)) == 1

    asyncio.run(run())
    assert client.calls == 19
    assert "HTTP 503" in caplog.text
    assert "TokAAA" not in caplog.text
    assert "test-key" not in caplog.text
    assert db._conn.execute(
        "SELECT recheck_1h_status, recheck_1h_attempts FROM token_checks WHERE id = ?",
        (logged.check_id,),
    ).fetchone()[:] == ("unresolved", 19)
    db.close()
