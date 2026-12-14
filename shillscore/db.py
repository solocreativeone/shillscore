"""SQLite persistence for token checks, 1h/24h rechecks, /stats, and ShillScore /leaderboard."""

from __future__ import annotations

import json
import os
import sqlite3
import statistics
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

Horizon = Literal["1h", "24h"]
RecheckStatus = Literal["pending", "resolved", "unresolved"]

RECHECK_RETRY_INTERVAL = timedelta(minutes=10)
RECHECK_RETRY_WINDOW = timedelta(hours=3)
MIN_RANKED_RESOLVED_CALLS = 3


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _short_addr(addr: str) -> str:
    if len(addr) <= 10:
        return addr
    return f"{addr[:4]}...{addr[-4:]}"


@dataclass(frozen=True)
class LoggedCheckResult:
    """Result returned when logging a token check."""

    check_id: int
    is_first_group_call: bool
    original_sharer_name: str | None
    original_called_at: str | None


@dataclass(frozen=True)
class PendingRecheck:
    """A due 1h or 24h price recheck task."""

    check_id: int
    horizon: Horizon
    token_address: str
    entry_price_usd: float | None
    attempts: int
    due_at: str


@dataclass(frozen=True)
class VerdictStats:
    """Per-verdict outcome summary within a group."""

    verdict: str
    count: int
    resolved_1h: int
    pending_1h: int
    unresolved_1h: int
    median_1h_pct: float | None
    resolved_24h: int
    pending_24h: int
    unresolved_24h: int
    median_24h_pct: float | None


@dataclass(frozen=True)
class UnresolvedTokenInfo:
    """Details about a token check whose 24h price return is unresolved."""

    token_address: str
    token_symbol: str | None
    verdict: str
    sharer_display_name: str
    created_at: str

    @property
    def label(self) -> str:
        if self.token_symbol:
            return f"{self.token_symbol} ({_short_addr(self.token_address)})"
        return _short_addr(self.token_address)


@dataclass(frozen=True)
class GroupStats:
    """Aggregated /stats report for a single Telegram chat/group."""

    chat_id: int
    total_checks: int
    unique_calls: int
    by_verdict: tuple[VerdictStats, ...]
    resolved_1h: int
    pending_1h: int
    unresolved_1h: int
    median_1h_pct: float | None
    resolved_24h: int
    pending_24h: int
    unresolved_24h: int
    median_24h_pct: float | None
    unresolved_24h_tokens: tuple[UnresolvedTokenInfo, ...]


@dataclass(frozen=True)
class UserShillScore:
    """Per-sharer ShillScore summary in a group."""

    user_id: int
    username: str | None
    display_name: str
    total_calls: int
    resolved_calls: int
    pending_calls: int
    unresolved_calls: int
    shill_score_pct: float | None
    unresolved_tokens: tuple[str, ...]


@dataclass(frozen=True)
class GroupLeaderboard:
    """Per-group ShillScore leaderboard."""

    chat_id: int
    ranked: tuple[UserShillScore, ...]
    unranked: tuple[UserShillScore, ...]
    total_calls: int
    total_unresolved: int


class Database:
    """Thread-safe SQLite store for ShillScore."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._lock = threading.Lock()
        if db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS token_checks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    chat_type TEXT NOT NULL,
                    message_id INTEGER,
                    sharer_user_id INTEGER NOT NULL,
                    sharer_username TEXT,
                    sharer_display_name TEXT NOT NULL,
                    token_address TEXT NOT NULL,
                    token_symbol TEXT,
                    token_name TEXT,
                    gt_score REAL,
                    verdict TEXT NOT NULL,
                    reasons_json TEXT NOT NULL,
                    liquidity_usd REAL,
                    volume_24h_usd REAL,
                    pool_age_hours REAL,
                    top10_holders_pct REAL,
                    mint_authority TEXT,
                    freeze_authority TEXT,
                    entry_price_usd REAL,
                    is_first_group_call INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    recheck_1h_due_at TEXT NOT NULL,
                    recheck_1h_status TEXT NOT NULL DEFAULT 'pending',
                    recheck_1h_attempts INTEGER NOT NULL DEFAULT 0,
                    recheck_1h_at TEXT,
                    price_1h_fetched_at TEXT,
                    price_1h_usd REAL,
                    return_1h_pct REAL,
                    recheck_24h_due_at TEXT NOT NULL,
                    recheck_24h_status TEXT NOT NULL DEFAULT 'pending',
                    recheck_24h_attempts INTEGER NOT NULL DEFAULT 0,
                    recheck_24h_at TEXT,
                    price_24h_fetched_at TEXT,
                    price_24h_usd REAL,
                    return_24h_pct REAL
                );

                CREATE TABLE IF NOT EXISTS daily_call_usage (
                    chat_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    usage_date TEXT NOT NULL,
                    calls_used INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (chat_id, user_id, usage_date)
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_first_call_per_group_token
                ON token_checks(chat_id, token_address)
                WHERE is_first_group_call = 1;

                CREATE INDEX IF NOT EXISTS idx_recheck_1h_pending
                ON token_checks(recheck_1h_status, recheck_1h_due_at);

                CREATE INDEX IF NOT EXISTS idx_recheck_24h_pending
                ON token_checks(recheck_24h_status, recheck_24h_due_at);

                CREATE INDEX IF NOT EXISTS idx_chat_created
                ON token_checks(chat_id, created_at);
                """
            )
            cols = {
                str(row["name"])
                for row in self._conn.execute("PRAGMA table_info(token_checks);").fetchall()
            }
            for col_name in ("mint_authority", "freeze_authority"):
                if col_name not in cols:
                    self._conn.execute(f"ALTER TABLE token_checks ADD COLUMN {col_name} TEXT;")
            if "gt_score" not in cols:
                self._conn.execute("ALTER TABLE token_checks ADD COLUMN gt_score REAL;")
            for col_name in ("price_1h_fetched_at", "price_24h_fetched_at"):
                if col_name not in cols:
                    self._conn.execute(f"ALTER TABLE token_checks ADD COLUMN {col_name} TEXT;")
            if {"chat_id", "sharer_user_id", "created_at"}.issubset(cols):
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO daily_call_usage (chat_id, user_id, usage_date, calls_used)
                    SELECT chat_id, sharer_user_id, substr(created_at, 1, 10), COUNT(*)
                    FROM token_checks
                    GROUP BY chat_id, sharer_user_id, substr(created_at, 1, 10)
                    """
                )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def reserve_daily_call_slots(
        self,
        *,
        chat_id: int,
        user_id: int,
        requested: int,
        limit: int,
        now: datetime | None = None,
    ) -> tuple[int, int]:
        """Reserve up to ``limit`` submitted checks for one user/group UTC day.

        Returns (accepted_slots, remaining_slots). Reservations happen before API
        requests, so failed lookups still consume a slot and concurrent updates
        cannot push a user over the limit.
        """
        if requested < 0:
            raise ValueError("requested must be >= 0")
        if limit < 1:
            raise ValueError("limit must be >= 1")

        usage_date = (now or _utc_now()).astimezone(timezone.utc).date().isoformat()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE;")
            try:
                row = self._conn.execute(
                    """
                    SELECT calls_used FROM daily_call_usage
                    WHERE chat_id = ? AND user_id = ? AND usage_date = ?
                    """,
                    (chat_id, user_id, usage_date),
                ).fetchone()
                used = int(row["calls_used"]) if row is not None else 0
                accepted = min(requested, max(0, limit - used))
                if accepted:
                    self._conn.execute(
                        """
                        INSERT INTO daily_call_usage (chat_id, user_id, usage_date, calls_used)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(chat_id, user_id, usage_date)
                        DO UPDATE SET calls_used = calls_used + excluded.calls_used
                        """,
                        (chat_id, user_id, usage_date, accepted),
                    )
                self._conn.execute("COMMIT;")
                return accepted, max(0, limit - used - accepted)
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def log_token_check(
        self,
        *,
        chat_id: int,
        chat_type: str,
        message_id: int | None,
        sharer_user_id: int,
        sharer_username: str | None,
        sharer_display_name: str,
        token_address: str,
        token_symbol: str | None,
        token_name: str | None,
        gt_score: float | None = None,
        verdict: str,
        reasons: tuple[str, ...] | list[str],
        liquidity_usd: float | None,
        volume_24h_usd: float | None,
        pool_age_hours: float | None,
        top10_holders_pct: float | None,
        entry_price_usd: float | None,
        mint_authority: str | None = None,
        freeze_authority: str | None = None,
        created_at: datetime | None = None,
    ) -> LoggedCheckResult:
        """Persist a token check and schedule 1h and 24h rechecks."""
        now = (created_at or _utc_now()).astimezone(timezone.utc)
        now_iso = _to_iso(now)
        due_1h_iso = _to_iso(now + timedelta(hours=1))
        due_24h_iso = _to_iso(now + timedelta(hours=24))
        reasons_json = json.dumps(list(reasons))

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE;")
            try:
                existing = self._conn.execute(
                    """
                    SELECT sharer_display_name, created_at
                    FROM token_checks
                    WHERE chat_id = ? AND token_address = ? AND is_first_group_call = 1
                    LIMIT 1
                    """,
                    (chat_id, token_address),
                ).fetchone()

                if existing is None:
                    is_first = 1
                    orig_sharer = None
                    orig_time = None
                else:
                    is_first = 0
                    orig_sharer = str(existing["sharer_display_name"])
                    orig_time = str(existing["created_at"])

                cursor = self._conn.execute(
                    """
                    INSERT INTO token_checks (
                        chat_id, chat_type, message_id,
                        sharer_user_id, sharer_username, sharer_display_name,
                        token_address, token_symbol, token_name,
                        gt_score,
                        verdict, reasons_json,
                        liquidity_usd, volume_24h_usd, pool_age_hours, top10_holders_pct,
                        mint_authority, freeze_authority,
                        entry_price_usd, is_first_group_call,
                        created_at,
                        recheck_1h_due_at, recheck_1h_status,
                        recheck_24h_due_at, recheck_24h_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, 'pending')
                    """,
                    (
                        chat_id,
                        chat_type,
                        message_id,
                        sharer_user_id,
                        sharer_username,
                        sharer_display_name,
                        token_address,
                        token_symbol,
                        token_name,
                        gt_score,
                        verdict,
                        reasons_json,
                        liquidity_usd,
                        volume_24h_usd,
                        pool_age_hours,
                        top10_holders_pct,
                        mint_authority,
                        freeze_authority,
                        entry_price_usd,
                        is_first,
                        now_iso,
                        due_1h_iso,
                        due_24h_iso,
                    ),
                )
                check_id = int(cursor.lastrowid)
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

        return LoggedCheckResult(
            check_id=check_id,
            is_first_group_call=bool(is_first),
            original_sharer_name=orig_sharer,
            original_called_at=orig_time,
        )

    def get_due_rechecks(
        self,
        *,
        now: datetime | None = None,
        limit: int = 50,
    ) -> list[PendingRecheck]:
        """Return pending rechecks that are due for a retry or past their retry window."""
        now_iso = _to_iso((now or _utc_now()).astimezone(timezone.utc))
        tasks: list[PendingRecheck] = []
        retry_minutes = int(RECHECK_RETRY_INTERVAL.total_seconds() // 60)
        window_minutes = int(RECHECK_RETRY_WINDOW.total_seconds() // 60)
        eligible = """recheck_{h}_status = 'pending'
            AND datetime(recheck_{h}_due_at) <= datetime(?)
            AND (
                (recheck_{h}_at IS NULL AND datetime(recheck_{h}_due_at) <= datetime(?))
                OR (recheck_{h}_at IS NOT NULL AND datetime(recheck_{h}_at, printf('+%d minutes', ?)) <= datetime(?))
                OR datetime(recheck_{h}_due_at, '+{window} minutes') <= datetime(?)
            )"""
        eligible_1h = eligible.format(h="1h", window=window_minutes)
        eligible_24h = eligible.format(h="24h", window=window_minutes)

        with self._lock:
            rows_1h = self._conn.execute(
                f"""
                SELECT id, token_address, entry_price_usd, recheck_1h_attempts, recheck_1h_due_at
                FROM token_checks
                WHERE {eligible_1h}
                ORDER BY recheck_1h_due_at ASC
                LIMIT ?
                """,
                (now_iso, now_iso, retry_minutes, now_iso, now_iso, limit),
            ).fetchall()

            for row in rows_1h:
                tasks.append(
                    PendingRecheck(
                        check_id=int(row["id"]),
                        horizon="1h",
                        token_address=str(row["token_address"]),
                        entry_price_usd=row["entry_price_usd"],
                        attempts=int(row["recheck_1h_attempts"]),
                        due_at=str(row["recheck_1h_due_at"]),
                    )
                )

            remaining = max(0, limit - len(tasks))
            if remaining > 0:
                rows_24h = self._conn.execute(
                    f"""
                    SELECT id, token_address, entry_price_usd, recheck_24h_attempts, recheck_24h_due_at
                    FROM token_checks
                    WHERE {eligible_24h}
                    ORDER BY recheck_24h_due_at ASC
                    LIMIT ?
                    """,
                    (now_iso, now_iso, retry_minutes, now_iso, now_iso, remaining),
                ).fetchall()

                for row in rows_24h:
                    tasks.append(
                        PendingRecheck(
                            check_id=int(row["id"]),
                            horizon="24h",
                            token_address=str(row["token_address"]),
                            entry_price_usd=row["entry_price_usd"],
                            attempts=int(row["recheck_24h_attempts"]),
                            due_at=str(row["recheck_24h_due_at"]),
                        )
                    )

        return tasks

    def record_recheck_price(
        self,
        check_id: int,
        horizon: Horizon,
        price_usd: float | None,
        *,
        checked_at: datetime | None = None,
    ) -> RecheckStatus:
        """Record a recheck result, returning the new status ('resolved', 'pending', or 'unresolved')."""
        checked_iso = _to_iso((checked_at or _utc_now()).astimezone(timezone.utc))
        prefix = "recheck_1h" if horizon == "1h" else "recheck_24h"
        price_col = "price_1h_usd" if horizon == "1h" else "price_24h_usd"
        fetched_col = "price_1h_fetched_at" if horizon == "1h" else "price_24h_fetched_at"
        return_col = "return_1h_pct" if horizon == "1h" else "return_24h_pct"

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE;")
            try:
                row = self._conn.execute(
                    f"SELECT entry_price_usd, {prefix}_attempts, {prefix}_due_at FROM token_checks WHERE id = ?",
                    (check_id,),
                ).fetchone()
                if row is None:
                    self._conn.execute("ROLLBACK;")
                    return "unresolved"

                entry_price = row["entry_price_usd"]
                attempts = int(row[f"{prefix}_attempts"]) + 1
                due_at = datetime.fromisoformat(str(row[f"{prefix}_due_at"])).astimezone(timezone.utc)
                fetched_at = datetime.fromisoformat(checked_iso).astimezone(timezone.utc)
                within_window = due_at <= fetched_at <= due_at + RECHECK_RETRY_WINDOW

                # If entry price was never available, we cannot compute a return -> unresolved.
                if entry_price is None or entry_price <= 0:
                    self._conn.execute(
                        f"""
                        UPDATE token_checks
                        SET {prefix}_status = 'unresolved',
                            {prefix}_attempts = ?,
                            {prefix}_at = ?,
                            {fetched_col} = NULL,
                            {price_col} = ?,
                            {return_col} = NULL
                        WHERE id = ?
                        """,
                        (attempts, checked_iso, price_usd, check_id),
                    )
                    self._conn.execute("COMMIT;")
                    return "unresolved"

                if price_usd is not None and price_usd > 0 and within_window:
                    return_pct = ((price_usd - entry_price) / entry_price) * 100.0
                    self._conn.execute(
                        f"""
                        UPDATE token_checks
                        SET {prefix}_status = 'resolved',
                            {prefix}_attempts = ?,
                            {prefix}_at = ?,
                            {fetched_col} = ?,
                            {price_col} = ?,
                            {return_col} = ?
                        WHERE id = ?
                        """,
                        (attempts, checked_iso, checked_iso, price_usd, return_pct, check_id),
                    )
                    self._conn.execute("COMMIT;")
                    return "resolved"

                # Keep retrying on the 10-minute cadence until the 3-hour window ends.
                new_status: RecheckStatus = (
                    "unresolved"
                    if fetched_at >= due_at + RECHECK_RETRY_WINDOW
                    else "pending"
                )
                self._conn.execute(
                    f"""
                    UPDATE token_checks
                    SET {prefix}_status = ?,
                        {prefix}_attempts = ?,
                        {prefix}_at = ?
                    WHERE id = ?
                    """,
                    (new_status, attempts, checked_iso, check_id),
                )
                self._conn.execute("COMMIT;")
                return new_status
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def expire_recheck(self, check_id: int, horizon: Horizon, *, checked_at: datetime) -> None:
        """Mark a pending recheck unresolved after its three-hour fetch window expires."""
        checked_iso = _to_iso(checked_at.astimezone(timezone.utc))
        prefix = "recheck_1h" if horizon == "1h" else "recheck_24h"
        with self._lock:
            self._conn.execute(
                f"""UPDATE token_checks SET {prefix}_status = 'unresolved', {prefix}_at = ?
                    WHERE id = ? AND {prefix}_status = 'pending'""",
                (checked_iso, check_id),
            )

    def get_group_stats(self, chat_id: int) -> GroupStats:
        """Return per-group /stats across all verdicts and 1h/24h recheck outcomes."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT
                    token_address, token_symbol, verdict, sharer_display_name,
                    is_first_group_call, created_at,
                    recheck_1h_status, return_1h_pct,
                    recheck_24h_status, return_24h_pct
                FROM token_checks
                WHERE chat_id = ?
                ORDER BY created_at DESC, id DESC
                """,
                (chat_id,),
            ).fetchall()

        total_checks = len(rows)
        unique_calls = sum(1 for r in rows if int(r["is_first_group_call"]) == 1)

        by_verdict_list: list[VerdictStats] = []
        for verdict_name in ("PASS", "CAUTION", "AVOID"):
            subset = [r for r in rows if r["verdict"] == verdict_name]
            r1 = [float(r["return_1h_pct"]) for r in subset if r["recheck_1h_status"] == "resolved" and r["return_1h_pct"] is not None]
            r24 = [float(r["return_24h_pct"]) for r in subset if r["recheck_24h_status"] == "resolved" and r["return_24h_pct"] is not None]
            by_verdict_list.append(
                VerdictStats(
                    verdict=verdict_name,
                    count=len(subset),
                    resolved_1h=sum(1 for r in subset if r["recheck_1h_status"] == "resolved"),
                    pending_1h=sum(1 for r in subset if r["recheck_1h_status"] == "pending"),
                    unresolved_1h=sum(1 for r in subset if r["recheck_1h_status"] == "unresolved"),
                    median_1h_pct=statistics.median(r1) if r1 else None,
                    resolved_24h=sum(1 for r in subset if r["recheck_24h_status"] == "resolved"),
                    pending_24h=sum(1 for r in subset if r["recheck_24h_status"] == "pending"),
                    unresolved_24h=sum(1 for r in subset if r["recheck_24h_status"] == "unresolved"),
                    median_24h_pct=statistics.median(r24) if r24 else None,
                )
            )

        all_r1 = [float(r["return_1h_pct"]) for r in rows if r["recheck_1h_status"] == "resolved" and r["return_1h_pct"] is not None]
        all_r24 = [float(r["return_24h_pct"]) for r in rows if r["recheck_24h_status"] == "resolved" and r["return_24h_pct"] is not None]

        unresolved_tokens = tuple(
            UnresolvedTokenInfo(
                token_address=str(r["token_address"]),
                token_symbol=r["token_symbol"],
                verdict=str(r["verdict"]),
                sharer_display_name=str(r["sharer_display_name"]),
                created_at=str(r["created_at"]),
            )
            for r in rows
            if r["recheck_24h_status"] == "unresolved"
        )

        return GroupStats(
            chat_id=chat_id,
            total_checks=total_checks,
            unique_calls=unique_calls,
            by_verdict=tuple(by_verdict_list),
            resolved_1h=sum(1 for r in rows if r["recheck_1h_status"] == "resolved"),
            pending_1h=sum(1 for r in rows if r["recheck_1h_status"] == "pending"),
            unresolved_1h=sum(1 for r in rows if r["recheck_1h_status"] == "unresolved"),
            median_1h_pct=statistics.median(all_r1) if all_r1 else None,
            resolved_24h=sum(1 for r in rows if r["recheck_24h_status"] == "resolved"),
            pending_24h=sum(1 for r in rows if r["recheck_24h_status"] == "pending"),
            unresolved_24h=sum(1 for r in rows if r["recheck_24h_status"] == "unresolved"),
            median_24h_pct=statistics.median(all_r24) if all_r24 else None,
            unresolved_24h_tokens=unresolved_tokens,
        )

    def get_group_leaderboard(
        self,
        chat_id: int,
        *,
        min_calls_to_rank: int = MIN_RANKED_RESOLVED_CALLS,
    ) -> GroupLeaderboard:
        """Compute the per-group ShillScore leaderboard.

        Only the first share of each token in the group is counted.
        ShillScore = median 24h price return (%) of a user's resolved calls.
        Users are ranked only when they have >= min_calls_to_rank resolved 24h calls.
        Unresolved 24h tokens are always tracked and returned explicitly.
        """
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT
                    sharer_user_id, sharer_username, sharer_display_name,
                    token_address, token_symbol,
                    recheck_24h_status, return_24h_pct
                FROM token_checks
                WHERE chat_id = ? AND is_first_group_call = 1
                ORDER BY created_at ASC, id ASC
                """,
                (chat_id,),
            ).fetchall()

        grouped: dict[int, dict] = {}
        for r in rows:
            uid = int(r["sharer_user_id"])
            bucket = grouped.setdefault(
                uid,
                {
                    "user_id": uid,
                    "username": r["sharer_username"],
                    "display_name": str(r["sharer_display_name"]),
                    "total_calls": 0,
                    "resolved_returns": [],
                    "pending_calls": 0,
                    "unresolved_tokens": [],
                },
            )
            # Keep the most recent name/username seen
            bucket["username"] = r["sharer_username"] or bucket["username"]
            bucket["display_name"] = str(r["sharer_display_name"])
            bucket["total_calls"] += 1

            status = r["recheck_24h_status"]
            if status == "resolved" and r["return_24h_pct"] is not None:
                bucket["resolved_returns"].append(float(r["return_24h_pct"]))
            elif status == "pending":
                bucket["pending_calls"] += 1
            else:
                sym = r["token_symbol"]
                addr = str(r["token_address"])
                label = f"{sym} ({_short_addr(addr)})" if sym else _short_addr(addr)
                bucket["unresolved_tokens"].append(label)

        ranked_list: list[UserShillScore] = []
        unranked_list: list[UserShillScore] = []
        total_unresolved = 0

        for b in grouped.values():
            resolved_returns: list[float] = b["resolved_returns"]
            unresolved_tokens = tuple(b["unresolved_tokens"])
            total_unresolved += len(unresolved_tokens)
            score = statistics.median(resolved_returns) if resolved_returns else None

            entry = UserShillScore(
                user_id=b["user_id"],
                username=b["username"],
                display_name=b["display_name"],
                total_calls=b["total_calls"],
                resolved_calls=len(resolved_returns),
                pending_calls=b["pending_calls"],
                unresolved_calls=len(unresolved_tokens),
                shill_score_pct=score,
                unresolved_tokens=unresolved_tokens,
            )
            if entry.resolved_calls >= min_calls_to_rank and entry.shill_score_pct is not None:
                ranked_list.append(entry)
            else:
                unranked_list.append(entry)

        ranked_list.sort(
            key=lambda u: (
                -(u.shill_score_pct if u.shill_score_pct is not None else float("-inf")),
                -u.resolved_calls,
                -u.total_calls,
                u.display_name.lower(),
            )
        )
        unranked_list.sort(
            key=lambda u: (
                -u.total_calls,
                -u.resolved_calls,
                u.display_name.lower(),
            )
        )

        return GroupLeaderboard(
            chat_id=chat_id,
            ranked=tuple(ranked_list),
            unranked=tuple(unranked_list),
            total_calls=len(rows),
            total_unresolved=total_unresolved,
        )
