"""Concurrent startup against disposable analytics and audit stores."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import closing
from threading import Barrier, Event

import pytest
from core.analytics_db import AnalyticsDB
from core.audit_db import AuditDB


@pytest.fixture(params=[AnalyticsDB, AuditDB], ids=["analytics", "audit"])
def store(request):
    if request.param is AnalyticsDB:
        return AnalyticsDB, "findings", "idx_findings_org", "default"
    return AuditDB, "audit_logs", "idx_audit_logs_org_id", None


def _legacy_store(path, table):
    with closing(sqlite3.connect(path)) as db:
        if table == "findings":
            db.executescript(
                """
                CREATE TABLE findings (
                    id TEXT PRIMARY KEY, severity TEXT, status TEXT, created_at TEXT
                );
                INSERT INTO findings VALUES ('old', 'info', 'open', '2025-01-01');
                """
            )
        else:
            db.executescript(
                """
                CREATE TABLE audit_logs (
                    id TEXT PRIMARY KEY, event_type TEXT, user_id TEXT, timestamp TEXT
                );
                INSERT INTO audit_logs VALUES
                    ('old', 'report_generated', 'u', '2025-01-01');
                """
            )


@pytest.mark.parametrize("initial", ["fresh", "legacy", "missing_index"])
def test_parallel_initialization(tmp_path, store, initial):
    manager, table, index, default = store
    path = tmp_path / "store.db"
    if initial != "fresh":
        _legacy_store(path, table)
    if initial == "missing_index":
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(f"ALTER TABLE {table} ADD COLUMN org_id TEXT")
            db.execute(f"UPDATE {table} SET org_id = 'retained'")

    ready = Barrier(8)

    def boot():
        ready.wait(timeout=5)
        manager(str(path))

    with ThreadPoolExecutor(max_workers=ready.parties) as pool:
        workers = [pool.submit(boot) for _ in range(ready.parties)]
        for worker in workers:
            worker.result()
    manager(str(path))  # An ordinary restart must also preserve the rows.

    with closing(sqlite3.connect(path)) as db:
        columns = db.execute(f"PRAGMA table_info({table})").fetchall()
        assert [row[1] for row in columns].count("org_id") == 1
        indexed = db.execute(f"PRAGMA index_info({index})").fetchall()
        assert [row[2] for row in indexed] == ["org_id"]
        org = "retained" if initial == "missing_index" else default
        expected = [] if initial == "fresh" else [("old", org)]
        assert db.execute(f"SELECT id, org_id FROM {table}").fetchall() == expected


def test_failed_index_creation_rolls_back_migration(tmp_path, store):
    manager, table, index, _ = store
    path = tmp_path / "legacy.db"
    _legacy_store(path, table)
    with closing(sqlite3.connect(path)) as db:
        # A name collision forces an error after the column was added.
        db.execute(f"CREATE TABLE {index} (id TEXT)")
        with pytest.raises(sqlite3.OperationalError, match=index):
            manager(str(path))
        assert "org_id" not in {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        assert db.execute(f"SELECT id FROM {table}").fetchall() == [("old",)]


def test_analytics_startup_waits_past_default_lock_timeout(tmp_path):
    path = tmp_path / "analytics.db"
    _legacy_store(path, "findings")
    attempting_lock = Event()

    def trace(sql):
        if sql.strip().upper().startswith("BEGIN IMMEDIATE"):
            attempting_lock.set()

    class TracedAnalyticsDB(AnalyticsDB):
        def _get_connection(self):
            conn = super()._get_connection()
            conn.set_trace_callback(trace)
            return conn

    with ThreadPoolExecutor(max_workers=1) as pool:
        with closing(sqlite3.connect(path)) as writer, writer:
            writer.execute("BEGIN IMMEDIATE")
            startup = pool.submit(TracedAnalyticsDB, str(path))
            # Start the clock at the actual lock attempt, not thread creation.
            assert attempting_lock.wait(timeout=2)
            done, _ = wait([startup], timeout=5.25)
        # The writer has now released its lock, including on assertion failure.
        db = startup.result(timeout=2)
        assert not done

    with closing(db._get_connection()) as conn:
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        row = conn.execute("SELECT id, org_id FROM findings").fetchone()
        assert tuple(row) == ("old", "default")
