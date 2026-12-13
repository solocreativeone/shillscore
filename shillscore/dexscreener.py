"""Resolve Dexscreener Solana pair URLs to token mint addresses."""

from __future__ import annotations

import logging
import re

import httpx

from shillscore.solana import is_valid_solana_address

logger = logging.getLogger(__name__)

DEXSCREENER_API_BASE_URL = "https://api.dexscreener.com"
SOLANA_URL_PAIR_RE = re.compile(
    r"https?://(?:www\.)?dexscreener\.com/solana/([A-Za-z0-9]{32,44})(?=[/?#\s]|$)",
    re.IGNORECASE,
)
WRAPPED_SOL_ADDRESS = "So11111111111111111111111111111111111111112"


def extract_dexscreener_pair_ids(text: str) -> list[str]:
    """Return unique pair IDs from Dexscreener Solana URLs in message text."""
    seen: set[str] = set()
    result: list[str] = []
    for match in SOLANA_URL_PAIR_RE.finditer(text or ""):
        pair_id = match.group(1)
        if pair_id not in seen:
            seen.add(pair_id)
            result.append(pair_id)
    return result


class DexScreenerClient:
    """Small async client for resolving a Dexscreener pair to its base token."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._timeout = timeout_seconds
        self._external_client = client
        self._owned_client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._owned_client is None or self._owned_client.is_closed:
            self._owned_client = httpx.AsyncClient(
                base_url=DEXSCREENER_API_BASE_URL,
                timeout=self._timeout,
                headers={"Accept": "application/json"},
            )
        return self._owned_client

    async def close(self) -> None:
        """Close the internally managed HTTP client, if any."""
        if self._owned_client is not None and not self._owned_client.is_closed:
            await self._owned_client.aclose()
            self._owned_client = None

    async def _fetch_pairs(self, path: str, *, params: dict[str, str] | None = None) -> list[dict]:
        client = await self._get_client()
        try:
            response = await client.get(path, params=params, timeout=self._timeout)
            if response.status_code != 200:
                return []
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.info("Dexscreener lookup failed (%s)", exc.__class__.__name__)
            return []

        pairs = payload.get("pairs") if isinstance(payload, dict) else None
        if not isinstance(pairs, list):
            return []
        return [pair for pair in pairs if isinstance(pair, dict)]

    async def resolve_solana_pair_token(self, pair_id: str) -> str | None:
        """Resolve a Solana pair address to its non-WSOL token mint."""
        pairs = await self._fetch_pairs(f"/latest/dex/pairs/solana/{pair_id}")
        if not pairs:
            # Dexscreener links may normalize the casing of a Solana URL path.
            # Search is accepted only when the returned pair address matches the
            # supplied ID case-insensitively, avoiding fuzzy symbol matches.
            search_pairs = await self._fetch_pairs(
                "/latest/dex/search", params={"q": pair_id}
            )
            pairs = [
                pair
                for pair in search_pairs
                if str(pair.get("chainId", "")).lower() == "solana"
                and str(pair.get("pairAddress", "")).casefold() == pair_id.casefold()
            ]

        solana_pairs = [
            pair for pair in pairs
            if str(pair.get("chainId", "")).lower() == "solana"
        ]
        if not solana_pairs:
            return None

        pair = next(
            (
                item for item in solana_pairs
                if str(item.get("pairAddress", "")).casefold() == pair_id.casefold()
            ),
            solana_pairs[0] if len(solana_pairs) == 1 else None,
        )
        if pair is None:
            return None

        base = pair.get("baseToken")
        quote = pair.get("quoteToken")
        base_address = base.get("address") if isinstance(base, dict) else None
        quote_address = quote.get("address") if isinstance(quote, dict) else None
        if base_address == WRAPPED_SOL_ADDRESS and is_valid_solana_address(quote_address):
            return quote_address
        if is_valid_solana_address(base_address):
            return base_address
        if is_valid_solana_address(quote_address):
            return quote_address
        return None
