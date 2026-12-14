"""Tests for SQLite persistence, pending rechecks across restarts, /stats, and ShillScore."""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from shillscore.db import Database


def _log_call(
    db: Database,
    *,
    chat_id: int = -1001,
    user_id: int = 1,
    display_name: str = "Alice",
    token_address: str = "Token11111111111111111111111111111111111111",
    token_symbol: str | None = "TKN",
    verdict: str = "PASS",
    entry_price: float | None = 1.0,
    created_at: datetime | None = None,
):
    return db.log_token_check(
        chat_id=chat_id,
        chat_type="supergroup",
        message_id=10,
        sharer_user_id=user_id,
        sharer_username=display_name.lower(),
        sharer_display_name=display_name,
        token_address=token_address,
        token_symbol=token_symbol,
        token_name=token_symbol,
        gt_score=59.32,
        verdict=verdict,
        reasons=["ok"],
        liquidity_usd=100_000.0,
        volume_24h_usd=50_000.0,
        pool_age_hours=100.0,
        top10_holders_pct=20.0,
        entry_price_usd=entry_price,
        created_at=created_at,
    )


def test_first_share_per_group_rule(tmp_path):
    db_file = str(tmp_path / "test.db")
    db = Database(db_file)
    t0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

    res1 = _log_call(db, chat_id=-100, user_id=1, display_name="Alice", token_address="AddrA", created_at=t0)
    res2 = _log_call(db, chat_id=-100, user_id=2, display_name="Bob", token_address="AddrA", created_at=t0 + timedelta(minutes=5))
    # Same token in a different group counts as first share in that group
    res3 = _log_call(db, chat_id=-200, user_id=2, display_name="Bob", token_address="AddrA", created_at=t0 + timedelta(minutes=10))

    assert res1.is_first_group_call is True
    assert res1.original_sharer_name is None
    stored_score = db._conn.execute(
        "SELECT gt_score FROM token_checks WHERE id = ?", (res1.check_id,)
    ).fetchone()[0]
    assert stored_score == pytest.approx(59.32)

    assert res2.is_first_group_call is False
    assert res2.original_sharer_name == "Alice"

    assert res3.is_first_group_call is True
    db.close()


def test_existing_database_migrates_gt_score_column(tmp_path):
    db_path = str(tmp_path / "migration.db")
    connection = sqlite3.connect(db_path)
    connection.execute(
        """
        CREATE TABLE token_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            token_address TEXT NOT NULL,
            is_first_group_call INTEGER NOT NULL DEFAULT 0,
            recheck_1h_status TEXT NOT NULL DEFAULT 'pending',
            recheck_1h_due_at TEXT NOT NULL,
            recheck_24h_status TEXT NOT NULL DEFAULT 'pending',
            recheck_24h_due_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    connection.close()

    migrated = Database(db_path)
    columns = {
        row[1]
        for row in migrated._conn.execute("PRAGMA table_info(token_checks)").fetchall()
    }
    assert "gt_score" in columns
    assert "price_1h_fetched_at" in columns
    assert "price_24h_fetched_at" in columns
    migrated.close()


def test_pending_rechecks_survive_restart(tmp_path):
    db_file = str(tmp_path / "restart.db")
    t0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

    db1 = Database(db_file)
    logged = _log_call(db1, entry_price=2.0, created_at=t0)
    assert db1.get_due_rechecks(now=t0 + timedelta(minutes=30)) == []
    db1.close()

    # Re-open database (simulating process restart 2 hours later)
    db2 = Database(db_file)
    due = db2.get_due_rechecks(now=t0 + timedelta(hours=2))
    assert len(due) == 1
    assert due[0].check_id == logged.check_id
    assert due[0].horizon == "1h"

    status_1h = db2.record_recheck_price(
        logged.check_id, "1h", 3.0, checked_at=t0 + timedelta(hours=2)
    )
    assert status_1h == "resolved"
    assert db2._conn.execute(
        "SELECT price_1h_fetched_at FROM token_checks WHERE id = ?", (logged.check_id,)
    ).fetchone()[0] == (t0 + timedelta(hours=2)).isoformat()

    # 24h is still pending until T0 + 24h
    assert db2.get_due_rechecks(now=t0 + timedelta(hours=23)) == []
    due_24 = db2.get_due_rechecks(now=t0 + timedelta(hours=24, minutes=1))
    assert len(due_24) == 1
    assert due_24[0].horizon == "24h"
    db2.close()


def test_recheck_retries_every_10_minutes_for_three_hours(tmp_path):
    db = Database(str(tmp_path / "retry-window.db"))
    created = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    logged = _log_call(db, entry_price=2.0, created_at=created)
    due = created + timedelta(hours=1)

    for attempt in range(18):
        at = due + timedelta(minutes=attempt * 10)
        assert len(db.get_due_rechecks(now=at)) == 1
        assert db.record_recheck_price(logged.check_id, "1h", None, checked_at=at) == "pending"
        assert db.get_due_rechecks(now=at + timedelta(minutes=9)) == []

    final_attempt = due + timedelta(hours=3)
    assert len(db.get_due_rechecks(now=final_attempt)) == 1
    assert db.record_recheck_price(
        logged.check_id, "1h", 3.0, checked_at=final_attempt
    ) == "resolved"
    assert db.get_due_rechecks(now=final_attempt + timedelta(minutes=10)) == []
    fetched_at = db._conn.execute(
        "SELECT price_1h_fetched_at FROM token_checks WHERE id = ?", (logged.check_id,)
    ).fetchone()[0]
    assert fetched_at == final_attempt.isoformat()
    db.close()


def test_price_fetched_after_retry_window_is_unresolved(tmp_path):
    db = Database(str(tmp_path / "stale-price.db"))
    created = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    logged = _log_call(db, entry_price=2.0, created_at=created)
    after_deadline = created + timedelta(hours=4, minutes=1)

    status = db.record_recheck_price(
        logged.check_id, "1h", 3.0, checked_at=after_deadline
    )
    assert status == "unresolved"
    row = db._conn.execute(
        "SELECT price_1h_usd, price_1h_fetched_at, return_1h_pct "
        "FROM token_checks WHERE id = ?",
        (logged.check_id,),
    ).fetchone()
    assert row["price_1h_usd"] is None
    assert row["price_1h_fetched_at"] is None
    assert row["return_1h_pct"] is None
    db.close()


def test_late_retry_waits_ten_minutes_after_last_attempt(tmp_path):
    db = Database(str(tmp_path / "late-retry.db"))
    created = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    logged = _log_call(db, entry_price=2.0, created_at=created)
    due = created + timedelta(hours=1)
    assert db.record_recheck_price(logged.check_id, "1h", None, checked_at=due) == "pending"

    delayed_attempt = due + timedelta(minutes=25)
    assert len(db.get_due_rechecks(now=delayed_attempt)) == 1
    assert db.record_recheck_price(
        logged.check_id, "1h", None, checked_at=delayed_attempt
    ) == "pending"
    assert db.get_due_rechecks(now=delayed_attempt + timedelta(minutes=9)) == []
    assert len(db.get_due_rechecks(now=delayed_attempt + timedelta(minutes=10))) == 1
    db.close()


def test_shillscore_median_threshold_and_unresolved(tmp_path):
    db = Database(str(tmp_path / "lb.db"))
    t0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)

    # Alice: 4 first-share calls -> 3 resolved (+100%, -50%, +20%) -> median = +20%, plus 1 unresolved
    a1 = _log_call(db, chat_id=-1, user_id=1, display_name="Alice", token_address="T1", token_symbol="TK1", entry_price=1.0, created_at=t0)
    a2 = _log_call(db, chat_id=-1, user_id=1, display_name="Alice", token_address="T2", token_symbol="TK2", entry_price=2.0, created_at=t0)
    a3 = _log_call(db, chat_id=-1, user_id=1, display_name="Alice", token_address="T3", token_symbol="TK3", entry_price=10.0, created_at=t0)
    a4 = _log_call(db, chat_id=-1, user_id=1, display_name="Alice", token_address="T4", token_symbol="DEAD", entry_price=1.0, created_at=t0)

    due_24h = t0 + timedelta(hours=24)
    db.record_recheck_price(a1.check_id, "24h", 2.0, checked_at=due_24h)   # +100%
    db.record_recheck_price(a2.check_id, "24h", 1.0, checked_at=due_24h)   # -50%
    db.record_recheck_price(a3.check_id, "24h", 12.0, checked_at=due_24h)  # +20%
    # Simulate failures every 10 minutes through the 3-hour retry window.
    for retry in range(19):
        st = db.record_recheck_price(
            a4.check_id, "24h", None,
            checked_at=due_24h + timedelta(minutes=retry * 10),
        )
    assert st == "unresolved"

    # Bob: 3 first-share calls -> +50%, +50%, +50% -> median = +50%
    for idx in range(3):
        b = _log_call(db, chat_id=-1, user_id=2, display_name="Bob", token_address=f"B{idx}", token_symbol=f"B{idx}", entry_price=1.0, created_at=t0)
        db.record_recheck_price(b.check_id, "24h", 1.5, checked_at=due_24h)

    # Carol: only 2 calls (should be unranked, not ranked)
    for idx in range(2):
        c = _log_call(db, chat_id=-1, user_id=3, display_name="Carol", token_address=f"C{idx}", token_symbol=f"C{idx}", entry_price=1.0, created_at=t0)
        db.record_recheck_price(c.check_id, "24h", 5.0, checked_at=due_24h)

    # Duplicate share by Carol of T1 in same group must NOT count
    dup = _log_call(db, chat_id=-1, user_id=3, display_name="Carol", token_address="T1", token_symbol="TK1", entry_price=1.0, created_at=t0)
    assert dup.is_first_group_call is False

    # Different group (-2) must stay isolated
    _log_call(db, chat_id=-2, user_id=9, display_name="Zoe", token_address="T1", token_symbol="TK1", entry_price=1.0, created_at=t0)

    lb = db.get_group_leaderboard(-1)
    assert [u.display_name for u in lb.ranked] == ["Bob", "Alice"]
    assert lb.ranked[0].shill_score_pct == pytest.approx(50.0)
    assert lb.ranked[0].total_calls == 3

    alice = lb.ranked[1]
    assert alice.shill_score_pct == pytest.approx(20.0)
    assert alice.total_calls == 4
    assert alice.resolved_calls == 3
    assert alice.unresolved_calls == 1
    assert len(alice.unresolved_tokens) == 1
    assert "DEAD" in alice.unresolved_tokens[0]

    assert len(lb.unranked) == 1
    assert lb.unranked[0].display_name == "Carol"
    assert lb.unranked[0].total_calls == 2

    stats = db.get_group_stats(-1)
    assert stats.total_checks == 10
    assert stats.unique_calls == 9
    assert stats.unresolved_24h == 1
    assert len(stats.unresolved_24h_tokens) == 1
    assert stats.unresolved_24h_tokens[0].token_symbol == "DEAD"

    db.close()


def test_authority_columns_persisted(tmp_path):
    db_file = str(tmp_path / "auth.db")
    db = Database(db_file)
    res = db.log_token_check(
        chat_id=-5,
        chat_type="group",
        message_id=99,
        sharer_user_id=1,
        sharer_username="alice",
        sharer_display_name="Alice",
        token_address="AuthToken1111111111111111111111111111111111",
        token_symbol="AUTH",
        token_name="Auth",
        verdict="CAUTION",
        reasons=["Mint Authority: active (yes)"],
        liquidity_usd=100_000.0,
        volume_24h_usd=50_000.0,
        pool_age_hours=100.0,
        top10_holders_pct=20.0,
        entry_price_usd=1.0,
        mint_authority="yes",
        freeze_authority="no",
    )
    row = db._conn.execute(
        "SELECT mint_authority, freeze_authority FROM token_checks WHERE id = ?",
        (res.check_id,),
    ).fetchone()
    assert row["mint_authority"] == "yes"
    assert row["freeze_authority"] == "no"
    db.close()
