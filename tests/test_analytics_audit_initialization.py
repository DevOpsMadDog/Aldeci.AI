"""Concurrent startup against disposable analytics and audit stores."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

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
