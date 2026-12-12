"""Exercise UserDB startup on shared, temporary SQLite databases."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest
from core.user_db import UserDB


def _parallel_boot(path):
    ready = Barrier(8)

    def boot():
        ready.wait(timeout=5)
        UserDB(str(path))

    with ThreadPoolExecutor(max_workers=ready.parties) as pool:
        workers = [pool.submit(boot) for _ in range(ready.parties)]
        for worker in workers:
            worker.result()


def _legacy_database(path):
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
                first_name TEXT NOT NULL, last_name TEXT NOT NULL, role TEXT NOT NULL,
                status TEXT NOT NULL, department TEXT, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, last_login_at TEXT
            );
            CREATE TABLE teams (
                id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, description TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE team_members (
                team_id TEXT NOT NULL, user_id TEXT NOT NULL, role TEXT NOT NULL,
                added_at TEXT NOT NULL, PRIMARY KEY (team_id, user_id)
            );
            INSERT INTO users VALUES ('u', 'u@example.test', 'unused', 'Old', 'User',
                'viewer', 'active', NULL, '2025-01-01', '2025-01-01', NULL);
            INSERT INTO teams VALUES ('t', 'Original', 'Notes', '2025-01-01', '2025-01-01');
            INSERT INTO team_members VALUES ('t', 'u', 'member', '2025-01-01');
            """
        )


@pytest.mark.parametrize("initial", ["empty", "legacy", "users_migrated"])
def test_parallel_boot(tmp_path, initial):
    path = tmp_path / "users.db"
    if initial != "empty":
        _legacy_database(path)
    if initial == "users_migrated":
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(
                "ALTER TABLE users ADD COLUMN org_id TEXT NOT NULL DEFAULT 'default'"
            )
            conn.execute("UPDATE users SET org_id = 'retained'")

    _parallel_boot(path)
    UserDB(str(path))  # Reopening the completed migration is also idempotent.

    with closing(sqlite3.connect(path)) as conn:
        for table in ("users", "teams"):
            columns = conn.execute(f"PRAGMA table_info({table})").fetchall()
            assert [row[1] for row in columns].count("org_id") == 1
            index = conn.execute(f"PRAGMA index_info(idx_{table}_org_id)").fetchall()
            assert [row[2] for row in index] == ["org_id"]
        if initial != "empty":
            org = "retained" if initial == "users_migrated" else "default"
            assert conn.execute("SELECT id, email, org_id FROM users").fetchall() == [
                ("u", "u@example.test", org)
            ]
            assert conn.execute("SELECT id, name, org_id FROM teams").fetchall() == [
                ("t", "Original", "default")
            ]
            assert conn.execute(
                "SELECT team_id, user_id FROM team_members"
            ).fetchall() == [("t", "u")]


def test_late_schema_failure_rolls_back_both_migrations(tmp_path):
    path = tmp_path / "legacy.db"
    _legacy_database(path)
    with closing(sqlite3.connect(path)) as conn:
        # A table name collision prevents the last index from being created.
        conn.execute("CREATE TABLE idx_teams_org_id (id TEXT)")
        with pytest.raises(sqlite3.OperationalError, match="idx_teams_org_id"):
            UserDB(str(path))
        for table in ("users", "teams"):
            assert "org_id" not in {
                row[1] for row in conn.execute(f"PRAGMA table_info({table})")
            }
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (1,)
