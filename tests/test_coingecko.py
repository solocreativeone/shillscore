"""Tests for the CoinGecko Onchain API Solana client."""

import asyncio
from datetime import datetime, timezone

import httpx
import pytest

from shillscore.coingecko import CoinGeckoAPIError, CoinGeckoClient

TOKEN_ADDR = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"


def _make_mock_client(handler):
    transport = httpx.MockTransport(handler)
    return httpx.AsyncClient(transport=transport)


def test_fetch_token_snapshot_full_data():
    captured_headers = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(request.headers.get("x-cg-pro-api-key"))
        path = request.url.path
        if path.endswith(f"/tokens/{TOKEN_ADDR}"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "name": "Bonk",
                            "symbol": "BONK",
                            "price_usd": "0.000025",
                            "total_reserve_in_usd": "1000000",
                            "volume_usd": {"h24": "5000000"},
                        }
                    }
                },
            )
        if path.endswith("/info"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "name": "Bonk",
                            "symbol": "BONK",
                            "gt_score": 59.32,
                            "holders": {
                                "count": 42000,
                                "distribution_percentage": {"top_10": "22.5"},
                            },
                            "mint_authority": "no",
                            "freeze_authority": "no",
                        }
                    }
                },
            )
        if path.endswith("/top_holders"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "holders": [
                                {"rank": 1, "percentage": "10.0"},
                                {"rank": 2, "percentage": "5.0"},
                            ]
                        }
                    }
                },
            )
        if path.endswith("/pools"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attributes": {
                                "address": "PoolSmall",
                                "name": "BONK / USDC",
                                "reserve_in_usd": "20000.0",
                                "pool_created_at": "2026-12-11T10:00:00Z",
                                "volume_usd": {"h24": "1000"},
                                "price_change_percentage": {"h24": "88.0"},
                            }
                        },
                        {
                            "attributes": {
                                "address": "PoolMain",
                                "name": "BONK / SOL",
                                "reserve_in_usd": "750000.5",
                                "pool_created_at": "2026-12-01T12:00:00Z",
                                "volume_usd": {"h24": "4500000"},
                                "price_change_percentage": {"h24": "-12.5"},
                            }
                        },
                    ]
                },
            )
        return httpx.Response(404)

    async def run():
        async with _make_mock_client(handler) as http_client:
            cg = CoinGeckoClient("test-key", client=http_client)
            now = datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)
            return await cg.fetch_token_snapshot(TOKEN_ADDR, now=now)

    snap = asyncio.run(run())
    assert snap.found is True
    assert snap.symbol == "BONK"
    assert snap.name == "Bonk"
    assert snap.price_usd == pytest.approx(0.000025)
    assert snap.gt_score == pytest.approx(59.32)
    assert snap.price_change_24h_pct == pytest.approx(-12.5)
    assert snap.liquidity_usd == pytest.approx(1000000.0)
    assert snap.volume_24h_usd == pytest.approx(5000000.0)
    assert snap.pool_age_hours == pytest.approx(240.0)
    assert snap.top10_holders_pct == pytest.approx(22.5)
    assert snap.holders_count == 42000
    assert snap.mint_authority == "no"
    assert snap.freeze_authority == "no"
    assert snap.primary_pool_name == "BONK / SOL"
    assert snap.pool_count == 2
    assert all(h == "test-key" for h in captured_headers)


def test_fetch_token_snapshot_oldest_pool_age_and_token_scope():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith(f"/tokens/{TOKEN_ADDR}"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "name": "Bonk",
                            "symbol": "BONK",
                            "price_usd": "0.000025",
                            "total_reserve_in_usd": "250000",
                            "volume_usd": {"h24": "80000"},
                        }
                    }
                },
            )
        if path.endswith("/pools"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attributes": {
                                "address": "PoolNewPrimary",
                                "name": "BONK / SOL",
                                "reserve_in_usd": "200000",
                                "pool_created_at": "2026-12-11T00:00:00Z",
                                "volume_usd": {"h24": "999999"},
                            }
                        },
                        {
                            "attributes": {
                                "address": "PoolOldest",
                                "name": "BONK / USDC",
                                "reserve_in_usd": "10000",
                                "pool_created_at": "2026-12-01T12:00:00Z",
                                "volume_usd": {"h24": "100"},
                            }
                        },
                    ]
                },
            )
        return httpx.Response(404)

    async def run():
        async with _make_mock_client(handler) as http_client:
            cg = CoinGeckoClient("test-key", client=http_client)
            now = datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)
            return await cg.fetch_token_snapshot(TOKEN_ADDR, now=now)

    snap = asyncio.run(run())
    assert snap.liquidity_usd == pytest.approx(250000.0)
    assert snap.volume_24h_usd == pytest.approx(80000.0)
    assert snap.primary_pool_name == "BONK / SOL"
    assert snap.pool_age_hours == pytest.approx(240.0)


def test_fetch_token_snapshot_no_pool_fallback_for_liquidity_or_volume():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith(f"/tokens/{TOKEN_ADDR}"):
            return httpx.Response(
                200,
                json={"data": {"attributes": {"name": "Bonk", "symbol": "BONK", "price_usd": "0.1"}}},
            )
        if path.endswith("/pools"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attributes": {
                                "address": "Pool1",
                                "name": "BONK / SOL",
                                "reserve_in_usd": "500000",
                                "pool_created_at": "2026-12-01T12:00:00Z",
                                "volume_usd": {"h24": "250000"},
                            }
                        }
                    ]
                },
            )
        return httpx.Response(404)

    async def run():
        async with _make_mock_client(handler) as http_client:
            cg = CoinGeckoClient("test-key", client=http_client)
            now = datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)
            return await cg.fetch_token_snapshot(TOKEN_ADDR, now=now)

    snap = asyncio.run(run())
    assert snap.liquidity_usd is None
    assert snap.volume_24h_usd is None
    assert snap.gt_score is None
    assert snap.price_change_24h_pct is None
    assert snap.primary_pool_name == "BONK / SOL"
    assert snap.pool_age_hours == pytest.approx(240.0)


def test_fetch_token_snapshot_fallback_top_holders_and_missing_info():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith(f"/tokens/{TOKEN_ADDR}"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "name": "TestToken",
                            "symbol": "TST",
                            "price_usd": "1.25",
                            "volume_usd": {"h24": "30000"},
                        }
                    }
                },
            )
        if path.endswith("/info"):
            return httpx.Response(404)
        if path.endswith("/top_holders"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "holders": [
                                {"rank": 1, "percentage": "18.5"},
                                {"rank": 2, "percentage": "14.0"},
                            ]
                        }
                    }
                },
            )
        if path.endswith("/pools"):
            return httpx.Response(200, json={"data": []})
        return httpx.Response(404)

    async def run():
        async with _make_mock_client(handler) as http_client:
            cg = CoinGeckoClient("test-key", client=http_client)
            return await cg.fetch_token_snapshot(TOKEN_ADDR)

    snap = asyncio.run(run())
    assert snap.found is True
    assert snap.top10_holders_pct == pytest.approx(32.5)
    assert snap.mint_authority is None
    assert snap.freeze_authority is None
    assert snap.liquidity_usd is None
    assert snap.pool_age_hours is None


def test_fetch_token_snapshot_authority_variants():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/info"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "name": "AuthToken",
                            "symbol": "AUTH",
                            "mint_authority": "yes",
                            "freeze_authority": None,
                        }
                    }
                },
            )
        if path.endswith(f"/tokens/{TOKEN_ADDR}"):
            return httpx.Response(
                200,
                json={"data": {"attributes": {"price_usd": "1.0", "volume_usd": {"h24": "50000"}}}},
            )
        return httpx.Response(200, json={"data": []})

    async def run():
        async with _make_mock_client(handler) as http_client:
            cg = CoinGeckoClient("test-key", client=http_client)
            return await cg.fetch_token_snapshot(TOKEN_ADDR)

    snap = asyncio.run(run())
    assert snap.mint_authority == "yes"
    assert snap.freeze_authority is None


def test_fetch_token_snapshot_not_found():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    async def run():
        async with _make_mock_client(handler) as http_client:
            cg = CoinGeckoClient("test-key", client=http_client)
            return await cg.fetch_token_snapshot(TOKEN_ADDR)

    snap = asyncio.run(run())
    assert snap.found is False
    assert snap.price_usd is None


def test_auth_error_raises_coingecko_api_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    async def run():
        async with _make_mock_client(handler) as http_client:
            cg = CoinGeckoClient("bad-key", client=http_client)
            return await cg.get_token_price_usd(TOKEN_ADDR)

    with pytest.raises(CoinGeckoAPIError):
        asyncio.run(run())


def test_fetch_pool_ohlcv_sorts_filters_and_handles_missing():
    captured_params = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if "/ohlcv/" in request.url.path:
            captured_params.update(dict(request.url.params))
            if "PoolMissing" in request.url.path:
                return httpx.Response(404)
            if "PoolForbidden" in request.url.path:
                return httpx.Response(403)
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "ohlcv_list": [
                                [1765412100, "1.05", "1.10", "1.02", "1.08", "2500.5"],
                                [1765411200, 1.00, 1.06, 0.99, 1.05, 1200.0],
                                [1765410300, 0.0, 1.0, 0.9, 1.0, 100.0],  # invalid zero open -> skipped
                                ["bad"],  # malformed -> skipped
                            ]
                        }
                    }
                },
            )
        return httpx.Response(404)

    async def run():
        async with _make_mock_client(handler) as http_client:
            cg = CoinGeckoClient("test-key", client=http_client)
            candles = await cg.fetch_pool_ohlcv("PoolMain", token_address=TOKEN_ADDR)
            missing = await cg.fetch_pool_ohlcv("PoolMissing", token_address=TOKEN_ADDR)
            forbidden = await cg.fetch_pool_ohlcv("PoolForbidden", token_address=TOKEN_ADDR)
            return candles, missing, forbidden

    candles, missing, forbidden = asyncio.run(run())
    assert len(candles) == 2
    assert [c.timestamp for c in candles] == [1765411200, 1765412100]
    assert candles[0].open == pytest.approx(1.00)
    assert candles[1].close == pytest.approx(1.08)
    assert captured_params["token"] == TOKEN_ADDR
    assert captured_params["currency"] == "usd"
    assert captured_params["aggregate"] == "15"
    assert missing == []
    assert forbidden == []
