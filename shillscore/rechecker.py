"""Background worker that processes pending 1h and 24h price rechecks."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from shillscore.coingecko import CoinGeckoAPIError, CoinGeckoClient
from shillscore.db import Database

logger = logging.getLogger(__name__)


class RecheckRunner:
    """Polls SQLite for overdue 1h/24h rechecks and resolves prices via CoinGecko."""

    def __init__(
        self,
        db: Database,
        coingecko: CoinGeckoClient,
        *,
        poll_seconds: int = 30,
        batch_size: int = 50,
    ) -> None:
        self._db = db
        self._coingecko = coingecko
        self._poll_seconds = poll_seconds
        self._batch_size = batch_size
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None

    async def run_once(self, *, now: datetime | None = None) -> int:
        """Process up to batch_size due rechecks and return the count processed."""
        current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        tasks = self._db.get_due_rechecks(now=current_time, limit=self._batch_size)
        if not tasks:
            return 0

        price_cache: dict[str, float | None] = {}
        processed = 0

        for task in tasks:
            if task.entry_price_usd is None or task.entry_price_usd <= 0:
                self._db.record_recheck_price(
                    task.check_id,
                    task.horizon,
                    None,
                    checked_at=current_time,
                )
                processed += 1
                continue

            if task.token_address not in price_cache:
                try:
                    price_cache[task.token_address] = await self._coingecko.get_token_price_usd(
                        task.token_address
                    )
                except CoinGeckoAPIError as exc:
                    logger.warning("Stopping recheck pass due to CoinGecko API error: %s", exc)
                    break
                except Exception as exc:
                    logger.warning(
                        "Unexpected error fetching recheck price for %s: %s",
                        task.token_address,
                        exc,
                    )
                    price_cache[task.token_address] = None

            price_usd = price_cache[task.token_address]
            status = self._db.record_recheck_price(
                task.check_id,
                task.horizon,
                price_usd,
                checked_at=current_time,
            )
            logger.debug(
                "Recheck %s for check_id=%s token=%s -> status=%s price=%s",
                task.horizon,
                task.check_id,
                task.token_address,
                status,
                price_usd,
            )
            processed += 1

        return processed

    async def _loop(self) -> None:
        logger.info("RecheckRunner started (poll=%ss)", self._poll_seconds)
        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except Exception:
                logger.exception("Unhandled error in RecheckRunner loop")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._poll_seconds)
            except asyncio.TimeoutError:
                continue
        logger.info("RecheckRunner stopped")

    def start(self) -> None:
        """Start the background recheck loop task if not already running."""
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(), name="shillscore-rechecker")

    async def stop(self) -> None:
        """Signal the background loop to stop and await its shutdown."""
        self._stop_event.set()
        if self._task is not None:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
