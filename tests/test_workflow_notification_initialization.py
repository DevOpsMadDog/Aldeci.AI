"""Disposable SQLite migration tests. No notification delivery is invoked."""

import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from core import notifications
from core.workflow_db import WorkflowDB

WORKFLOW = {"workflows": "idx_workflows_org_id"}
NOTIFICATIONS = {
    "alert_rules": "idx_rules_org",
    "notifications": "idx_notif_org",
}


def initialize_together(initializer, path):
    barrier = threading.Barrier(6, timeout=5)

    def start():
        barrier.wait()
        initializer(str(path))

    with ThreadPoolExecutor(max_workers=6) as pool:
        tasks = [pool.submit(start) for _ in range(6)]
        for task in tasks:
            task.result()


class InitializationTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def legacy(self, path, tables):
        with closing(sqlite3.connect(path)) as db:
            if tables == WORKFLOW:
                db.executescript(
                    """
                    CREATE TABLE workflows (
                        id TEXT PRIMARY KEY, name TEXT, description TEXT, steps TEXT,
                        triggers TEXT, enabled INTEGER, created_by TEXT,
                        created_at TEXT, updated_at TEXT
                    );
                    INSERT INTO workflows (id, name, enabled) VALUES ('old', 'x', 1);
                    """
                )
            else:
                db.executescript(notifications._SCHEMA)
                db.executescript(
                    """
                    INSERT INTO alert_rules
                    (id, name, conditions, channels, recipients, digest_frequency,
                     created_at, updated_at)
                    VALUES ('old', 'x', '{}', '[]', '[]', 'daily', 't', 't');
                    INSERT INTO notifications
                    (id, timestamp, rule_name, channel, recipient, subject, body)
                    VALUES ('old', 't', 'x', 'in_app', 'test', 'test', 'test');
                    """
                )

    def assert_schema(self, db, tables, owner):
        for table, index in tables.items():
            columns = list(db.execute(f"PRAGMA table_info({table})"))
            org = [column for column in columns if column[1] == "org_id"]
            self.assertEqual(len(org), 1)
            self.assertEqual(org[0][2:5], ("TEXT", 1, "'default'"))
            indexes = list(db.execute(f"PRAGMA index_info({index})"))
            self.assertEqual([row[2] for row in indexes], ["org_id"])
            rows = db.execute(f"SELECT id, org_id FROM {table}").fetchall()
            self.assertEqual(rows, [] if owner is None else [("old", owner)])

    def exercise(self, initializer, tables):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                path = self.root / ("legacy.db" if legacy else "new.db")
                if legacy:
                    self.legacy(path, tables)
                initialize_together(initializer, path)
                with closing(sqlite3.connect(path)) as db:
                    self.assert_schema(db, tables, "default" if legacy else None)
                    for table, index in tables.items():
                        db.execute(f"DROP INDEX {index}")
                        db.execute(f"UPDATE {table} SET org_id = 'existing'")
                    db.commit()
                initializer(str(path))
                with closing(sqlite3.connect(path)) as db:
                    self.assert_schema(db, tables, "existing" if legacy else None)

    def test_concurrent_workflow_initialization(self):
        self.exercise(WorkflowDB, WORKFLOW)

    def test_concurrent_notification_initialization(self):
        self.exercise(notifications.NotificationEngine, NOTIFICATIONS)

    def test_notification_retries_only_busy_wal_switch(self):
        class BusyOnce(sqlite3.Connection):
            attempts = 0
            error = sqlite3.SQLITE_BUSY

            def execute(self, sql, *args):
                if sql == "PRAGMA journal_mode=WAL":
                    self.attempts += 1
                    if self.attempts == 1:
                        exc = sqlite3.OperationalError("injected WAL failure")
                        exc.sqlite_errorcode = self.error
                        raise exc
                return super().execute(sql, *args)

        for code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_ERROR):
            path = self.root / f"{code}.db"
            conn = sqlite3.connect(path, factory=BusyOnce)
            conn.error = code
            with patch.object(sqlite3, "connect", return_value=conn):
                if code == sqlite3.SQLITE_BUSY:
                    notifications.NotificationEngine(str(path))
                    self.assertEqual(conn.attempts, 2)
                else:
                    with self.assertRaisesRegex(sqlite3.OperationalError, "injected"):
                        notifications.NotificationEngine(str(path))
                    self.assertEqual(conn.attempts, 1)
            with self.assertRaises(sqlite3.ProgrammingError):
                conn.execute("SELECT 1")

    def test_migration_is_atomic_and_can_be_retried(self):
        connect = sqlite3.connect

        class FailIndex(sqlite3.Connection):
            def execute(self, sql, *args):
                if sql.startswith("PRAGMA table_info") and not self.in_transaction:
                    raise AssertionError(
                        "schema inspected outside migration transaction"
                    )
                if sql.startswith("CREATE INDEX") and "(org_id)" in sql:
                    raise sqlite3.OperationalError("injected index failure")
                return super().execute(sql, *args)

        def failing_connection(*args, **kwargs):
            return connect(*args, **kwargs, factory=FailIndex)

        for initializer, tables in (
            (WorkflowDB, WORKFLOW),
            (notifications.NotificationEngine, NOTIFICATIONS),
        ):
            with self.subTest(initializer=initializer):
                path = self.root / initializer.__name__
                self.legacy(path, tables)
                with patch.object(sqlite3, "connect", failing_connection):
                    with self.assertRaisesRegex(sqlite3.OperationalError, "injected"):
                        initializer(str(path))
                with closing(connect(path)) as db:
                    for table in tables:
                        cols = db.execute(f"PRAGMA table_info({table})")
                        self.assertNotIn("org_id", [row[1] for row in cols])
                initializer(str(path))
                with closing(connect(path)) as db:
                    self.assert_schema(db, tables, "default")


if __name__ == "__main__":
    unittest.main()
