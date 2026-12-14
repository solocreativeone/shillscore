"""Async client for CoinGecko Analyst API Solana onchain endpoints."""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx


class CoinGeckoAPIError(RuntimeError):
    """Raised when CoinGecko API returns a non-recoverable error."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class OHLCVCandle:
    """Single OHLCV candle returned by CoinGecko's onchain pool OHLCV endpoint."""

    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class TokenSnapshot:
    """Normalized onchain snapshot for a Solana token."""

    address: str
    found: bool
    name: str | None = None
    symbol: str | None = None
    price_usd: float | None = None
    gt_score: float | None = None
    price_change_24h_pct: float | None = None
    liquidity_usd: float | None = None
    volume_24h_usd: float | None = None
    pool_age_hours: float | None = None
    pool_created_at: datetime | None = None
    top10_holders_pct: float | None = None
    holders_count: int | None = None
    mint_authority: str | None = None
    freeze_authority: str | None = None
    primary_pool_name: str | None = None
    primary_pool_address: str | None = None
    pool_count: int = 0
    errors: tuple[str, ...] = field(default_factory=tuple)


def _parse_float(value: Any, *, allow_zero: bool = True) -> float | None:
    """Safely parse a finite non-negative float from API strings/numbers."""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed < 0:
        return None
    if not allow_zero and parsed == 0.0:
        return None
    return parsed


def _parse_signed_float(value: Any) -> float | None:
    """Safely parse a finite float (including negative values) from API strings/numbers."""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _parse_int(value: Any) -> int | None:
    """Safely parse a non-negative integer."""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _parse_iso_datetime(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class CoinGeckoClient:
    """Lightweight async CoinGecko Onchain API client for Solana."""

    NETWORK = "solana"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://pro-api.coingecko.com/api/v3",
        timeout_seconds: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._external_client = client
        self._owned_client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._owned_client is None or self._owned_client.is_closed:
            self._owned_client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                headers={"Accept": "application/json"},
            )
        return self._owned_client

    async def close(self) -> None:
        """Close the internally managed HTTP client, if any."""
        if self._owned_client is not None and not self._owned_client.is_closed:
            await self._owned_client.aclose()
            self._owned_client = None

    async def _request_json(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        allow_404: bool = True,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Perform a GET request and return (payload, error_note)."""
        client = await self._get_client()
        url = path if self._external_client is None else f"{self._base_url}{path}"
        headers = {"x-cg-pro-api-key": self._api_key}

        last_error: str | None = None
        for attempt in range(2):
            try:
                resp = await client.get(url, params=params, headers=headers, timeout=self._timeout)
            except httpx.HTTPError as exc:
                last_error = f"{path}: network error ({exc.__class__.__name__})"
                if attempt == 0:
                    await asyncio.sleep(0.25)
                    continue
                return None, last_error

            if resp.status_code == 200:
                try:
                    data = resp.json()
                except ValueError:
                    return None, f"{path}: invalid JSON response"
                if isinstance(data, dict):
                    return data, None
                return None, f"{path}: unexpected JSON structure"

            if resp.status_code == 404 and allow_404:
                return None, f"{path}: not found (404)"

            if resp.status_code in (401, 403):
                raise CoinGeckoAPIError(
                    f"CoinGecko authentication/plan error ({resp.status_code}) on {path}",
                    status_code=resp.status_code,
                )

            if resp.status_code == 429 or resp.status_code >= 500:
                last_error = f"{path}: HTTP {resp.status_code}"
                if attempt == 0:
                    await asyncio.sleep(0.5)
                    continue
                return None, last_error

            return None, f"{path}: HTTP {resp.status_code}"

        return None, last_error

    async def get_token_price_usd(self, token_address: str) -> float | None:
        """Fetch current USD price for a Solana token via /tokens/{address}."""
        payload, _err = await self._request_json(
            f"/onchain/networks/{self.NETWORK}/tokens/{token_address}"
        )
        if not payload:
            return None
        attrs = ((payload.get("data") or {}).get("attributes")) or {}
        return _parse_float(attrs.get("price_usd"), allow_zero=False)

    async def get_token_price_usd_with_error(
        self, token_address: str
    ) -> tuple[float | None, str | None]:
        """Fetch a price and a URL-free reason when the response has no usable price."""
        try:
            payload, error = await self._request_json(
                f"/onchain/networks/{self.NETWORK}/tokens/{token_address}"
            )
        except CoinGeckoAPIError as exc:
            return None, f"HTTP {exc.status_code}" if exc.status_code else type(exc).__name__

        if error:
            reason = error.rsplit(": ", 1)[-1]
            if reason.startswith("network error (") and reason.endswith(")"):
                reason = reason[len("network error ("):-1]
            elif reason == "not found (404)":
                reason = "HTTP 404"
            elif reason == "invalid JSON response":
                reason = "InvalidJSONResponse"
            return None, reason
        if not payload:
            return None, "EmptyResponse"
        attrs = ((payload.get("data") or {}).get("attributes")) or {}
        price = _parse_float(attrs.get("price_usd"), allow_zero=False)
        return (price, None) if price is not None else (None, "MissingOrInvalidPrice")

    async def fetch_pool_ohlcv(
        self,
        pool_address: str,
        *,
        token_address: str | None = None,
        timeframe: str = "minute",
        aggregate: int = 15,
        limit: int = 96,
        currency: str = "usd",
    ) -> list[OHLCVCandle]:
        """Fetch OHLCV candles for a Solana pool from /pools/{pool}/ohlcv/{timeframe}."""
        if not pool_address:
            return []

        params: dict[str, Any] = {
            "aggregate": aggregate,
            "limit": limit,
            "currency": currency,
            "include_empty_intervals": "true",
        }
        if token_address:
            params["token"] = token_address

        try:
            payload, _err = await self._request_json(
                f"/onchain/networks/{self.NETWORK}/pools/{pool_address}/ohlcv/{timeframe}",
                params=params,
            )
        except CoinGeckoAPIError:
            return []

        attrs = _extract_attributes(payload)
        raw_list = attrs.get("ohlcv_list")
        if not isinstance(raw_list, list):
            return []

        by_ts: dict[int, OHLCVCandle] = {}
        for row in raw_list:
            if not isinstance(row, (list, tuple)) or len(row) < 6:
                continue
            ts = _parse_int(row[0])
            op = _parse_float(row[1], allow_zero=False)
            hi = _parse_float(row[2], allow_zero=False)
            lo = _parse_float(row[3], allow_zero=False)
            cl = _parse_float(row[4], allow_zero=False)
            vol = _parse_float(row[5])
            if ts is None or op is None or hi is None or lo is None or cl is None:
                continue
            by_ts[ts] = OHLCVCandle(
                timestamp=ts,
                open=op,
                high=hi,
                low=lo,
                close=cl,
                volume=vol if vol is not None else 0.0,
            )

        return [by_ts[ts] for ts in sorted(by_ts)]

    async def fetch_token_snapshot(
        self,
        token_address: str,
        *,
        now: datetime | None = None,
    ) -> TokenSnapshot:
        """Fetch token, token info, top holders, and pools from CoinGecko Onchain API."""
        current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)

        token_path = f"/onchain/networks/{self.NETWORK}/tokens/{token_address}"
        info_path = f"/onchain/networks/{self.NETWORK}/tokens/{token_address}/info"
        holders_path = f"/onchain/networks/{self.NETWORK}/tokens/{token_address}/top_holders"
        pools_path = f"/onchain/networks/{self.NETWORK}/tokens/{token_address}/pools"

        (
            (token_payload, token_err),
            (info_payload, info_err),
            (holders_payload, holders_err),
            (pools_payload, pools_err),
        ) = await asyncio.gather(
            self._request_json(token_path),
            self._request_json(info_path),
            self._request_json(holders_path, params={"holders": 10}),
            self._request_json(pools_path, params={"page": 1}),
        )

        errors = [err for err in (token_err, info_err, holders_err, pools_err) if err]

        token_attrs = _extract_attributes(token_payload)
        info_attrs = _extract_attributes(info_payload)
        holders_attrs = _extract_attributes(holders_payload)
        pools_list_raw = (pools_payload or {}).get("data")
        pools_list: list[dict[str, Any]] = pools_list_raw if isinstance(pools_list_raw, list) else []

        found = bool(token_attrs or info_attrs or pools_list)
        if not found:
            return TokenSnapshot(
                address=token_address,
                found=False,
                errors=tuple(errors),
            )

        name = _clean_str(token_attrs.get("name")) or _clean_str(info_attrs.get("name"))
        symbol = _clean_str(token_attrs.get("symbol")) or _clean_str(info_attrs.get("symbol"))
        price_usd = _parse_float(token_attrs.get("price_usd"), allow_zero=False)
        gt_score = _parse_float(info_attrs.get("gt_score"))
        if gt_score is not None and gt_score > 100:
            gt_score = None

        # Parse pools for oldest pool creation age and primary pool display metadata.
        primary_pool_attrs: dict[str, Any] | None = None
        best_reserve = -1.0
        pool_created_candidates: list[datetime] = []

        for pool in pools_list:
            attrs = pool.get("attributes") if isinstance(pool, dict) else None
            if not isinstance(attrs, dict):
                continue
            reserve = _parse_float(attrs.get("reserve_in_usd"))
            if reserve is not None and reserve > best_reserve:
                best_reserve = reserve
                primary_pool_attrs = attrs
            elif primary_pool_attrs is None:
                primary_pool_attrs = attrs

            created_dt = _parse_iso_datetime(attrs.get("pool_created_at"))
            if created_dt is not None:
                pool_created_candidates.append(created_dt)

        # Liquidity and 24h volume share the same token-level scope from /tokens/{address}.
        liquidity_usd = _parse_float(token_attrs.get("total_reserve_in_usd"))

        tok_vol_dict = token_attrs.get("volume_usd")
        volume_24h_usd = (
            _parse_float(tok_vol_dict.get("h24")) if isinstance(tok_vol_dict, dict) else None
        )

        pct_dict = (primary_pool_attrs or {}).get("price_change_percentage")
        price_change_24h_pct = (
            _parse_signed_float(pct_dict.get("h24")) if isinstance(pct_dict, dict) else None
        )

        # Pool age always uses the oldest pool returned for the token.
        pool_created_at: datetime | None = (
            min(pool_created_candidates) if pool_created_candidates else None
        )

        pool_age_hours: float | None = None
        if pool_created_at is not None:
            pool_age_hours = max(0.0, (current_time - pool_created_at).total_seconds() / 3600.0)

        # Fallback price from primary pool if token endpoint lacked price_usd
        if price_usd is None and primary_pool_attrs is not None:
            price_usd = _parse_float(
                primary_pool_attrs.get("token_price_usd")
                or primary_pool_attrs.get("base_token_price_usd"),
                allow_zero=False,
            )

        # Holder concentration: prefer /info distribution_percentage.top_10,
        # fallback to summing /top_holders entries.
        holders_info = info_attrs.get("holders") if isinstance(info_attrs.get("holders"), dict) else {}
        holders_count = _parse_int(holders_info.get("count"))
        dist_pct = holders_info.get("distribution_percentage")
        top10_holders_pct = (
            _parse_float(dist_pct.get("top_10")) if isinstance(dist_pct, dict) else None
        )

        if top10_holders_pct is None:
            top_list = holders_attrs.get("holders")
            if isinstance(top_list, list) and top_list:
                pcts = [
                    _parse_float(entry.get("percentage"))
                    for entry in top_list[:10]
                    if isinstance(entry, dict)
                ]
                valid_pcts = [p for p in pcts if p is not None]
                if valid_pcts:
                    top10_holders_pct = min(100.0, sum(valid_pcts))

        mint_authority = _parse_authority(info_attrs.get("mint_authority"))
        freeze_authority = _parse_authority(info_attrs.get("freeze_authority"))

        return TokenSnapshot(
            address=token_address,
            found=True,
            name=name,
            symbol=symbol,
            price_usd=price_usd,
            gt_score=gt_score,
            price_change_24h_pct=price_change_24h_pct,
            liquidity_usd=liquidity_usd,
            volume_24h_usd=volume_24h_usd,
            pool_age_hours=pool_age_hours,
            pool_created_at=pool_created_at,
            top10_holders_pct=top10_holders_pct,
            holders_count=holders_count,
            mint_authority=mint_authority,
            freeze_authority=freeze_authority,
            primary_pool_name=_clean_str((primary_pool_attrs or {}).get("name")),
            primary_pool_address=_clean_str((primary_pool_attrs or {}).get("address")),
            pool_count=len(pools_list),
            errors=tuple(errors),
        )


def _extract_attributes(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    if not isinstance(data, dict):
        return {}
    attrs = data.get("attributes")
    return attrs if isinstance(attrs, dict) else {}


def _clean_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return None


def _parse_authority(value: Any) -> str | None:
    """Normalize mint/freeze authority values from /tokens/{address}/info."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "yes" if value else "no"
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    lowered = stripped.lower()
    if not stripped or lowered in {"unknown", "null", "n/a", "na"}:
        return "unknown"
    if lowered in {"no", "false", "revoked", "disabled"}:
        return "no"
    if lowered in {"yes", "true", "active", "enabled"}:
        return "yes"
    return stripped
