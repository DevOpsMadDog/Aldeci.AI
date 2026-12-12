"""Concurrent SQLite startup and upgrades on temporary, synthetic databases."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest
from core.inventory_db import InventoryDB
from core.report_db import ReportDB

INVENTORY = """
    CREATE TABLE applications (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, criticality TEXT NOT NULL,
        status TEXT NOT NULL, owner_team TEXT, repository_url TEXT, environment TEXT NOT NULL,
        tags TEXT, metadata TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    INSERT INTO applications VALUES ('a', 'Catalog', NULL, 'low', 'active', 'ops',
        NULL, 'local', NULL, NULL, '2025-01-01', '2025-01-02');
"""
REPORTS = """
    CREATE TABLE reports (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, report_type TEXT NOT NULL,
        format TEXT NOT NULL, status TEXT NOT NULL, parameters TEXT, file_path TEXT,
        file_size INTEGER, generated_by TEXT, error_message TEXT, created_at TEXT NOT NULL,
        completed_at TEXT
    );
    CREATE TABLE report_schedules (
        id TEXT PRIMARY KEY, report_type TEXT NOT NULL, format TEXT NOT NULL,
        schedule_cron TEXT NOT NULL, parameters TEXT, enabled INTEGER NOT NULL,
        last_run_at TEXT, next_run_at TEXT, created_by TEXT, created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    INSERT INTO reports VALUES ('r', 'Monthly', 'custom', 'csv', 'pending',
        NULL, NULL, NULL, 'ops', NULL, '2025-01-01', NULL);
    INSERT INTO report_schedules VALUES ('s', 'custom', 'csv', '0 0 1 * *',
        NULL, 1, NULL, NULL, 'ops', '2025-01-01', '2025-01-02');
"""

databases = pytest.mark.parametrize(
    "manager,tables,schema",
    [
        (InventoryDB, ("applications",), INVENTORY),
        (ReportDB, ("reports", "report_schedules"), REPORTS),
    ],
)


def _parallel_boot(manager, path):
    ready = Barrier(8)

    def boot():
        ready.wait(timeout=5)
        manager(str(path))

    with ThreadPoolExecutor(max_workers=ready.parties) as pool:
        workers = [pool.submit(boot) for _ in range(ready.parties)]
        for worker in workers:
            worker.result()


@databases
@pytest.mark.parametrize("initial", ["fresh", "legacy", "first_table_migrated"])
def test_concurrent_initialization(tmp_path, manager, tables, schema, initial):
    path = tmp_path / "shared.db"
    expected = {table: [] for table in tables}
    if initial != "fresh":
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.executescript(schema)
            for table in tables:
                row = conn.execute(f"SELECT * FROM {table}").fetchone()
                org = "default"
                if initial == "first_table_migrated" and table == tables[0]:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN org_id TEXT NOT NULL DEFAULT 'default'"
                    )
                    conn.execute(f"UPDATE {table} SET org_id = 'retained'")
                    org = "retained"
                expected[table] = [(*row, org)]

    _parallel_boot(manager, path)
    manager(str(path))  # Reopening a completed upgrade is idempotent.
    with closing(sqlite3.connect(path)) as conn:
        for table in tables:
            columns = conn.execute(f"PRAGMA table_info({table})").fetchall()
            assert [c[1:5] for c in columns if c[1] == "org_id"] == [
                ("org_id", "TEXT", 1, "'default'")
            ]
            index = conn.execute(f"PRAGMA index_info(idx_{table}_org_id)")
            assert [c[2] for c in index] == ["org_id"]
            assert conn.execute(f"SELECT * FROM {table}").fetchall() == expected[table]


@databases
def test_late_failure_rolls_back_entire_upgrade(tmp_path, manager, tables, schema):
    path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(schema)
        # A name collision makes the last index creation fail.
        collision = f"idx_{tables[-1]}_org_id"
        conn.execute(f"CREATE TABLE {collision} (id TEXT)")
        with pytest.raises(sqlite3.OperationalError, match=collision):
            manager(str(path))
        for table in tables:
            columns = conn.execute(f"PRAGMA table_info({table})")
            assert "org_id" not in {c[1] for c in columns}
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (1,)
