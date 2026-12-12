"""Reproduce concurrent schema initialization using isolated SQLite files."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest
from core.secrets_db import SecretsDB


def legacy(path):
    # Only the columns referenced by startup indexes and a dummy row.
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript(
            """
            CREATE TABLE secret_findings (
              id TEXT PRIMARY KEY, secret_type TEXT, status TEXT, repository TEXT
            );
            INSERT INTO secret_findings (id) VALUES ('retained');
            """
        )


@pytest.mark.parametrize("initial", ["fresh", "legacy", "missing_index"])
def test_concurrent_starts_keep_one_tenant_column(tmp_path, initial):
    path = tmp_path / "tenant.db"
    if initial != "fresh":
        legacy(path)
    if initial == "missing_index":
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(
                "ALTER TABLE secret_findings ADD COLUMN org_id TEXT NOT NULL DEFAULT 'default'"
            )
            conn.execute("UPDATE secret_findings SET org_id = 'original'")
    ready = Barrier(8)

    def start():
        ready.wait(timeout=10)
        SecretsDB(str(path))

    with ThreadPoolExecutor(max_workers=ready.parties) as pool:
        jobs = [pool.submit(start) for _ in range(ready.parties)]
        for job in jobs:
            job.result()
    SecretsDB(str(path))
    with closing(sqlite3.connect(path)) as conn:
        cols = [row[1] for row in conn.execute("PRAGMA table_info(secret_findings)")]
        assert cols.count("org_id") == 1
        index = conn.execute("PRAGMA index_info(idx_secret_org)").fetchall()
        assert [row[2] for row in index] == ["org_id"]
        org = "original" if initial == "missing_index" else "default"
        expected = [] if initial == "fresh" else [("retained", org)]
        assert (
            conn.execute("SELECT id, org_id FROM secret_findings").fetchall()
            == expected
        )


def test_schema_and_row_survive_failed_migration(tmp_path):
    path = tmp_path / "tenant.db"
    legacy(path)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE idx_secret_org (id TEXT)")
        with pytest.raises(sqlite3.OperationalError, match="idx_secret_org"):
            SecretsDB(str(path))
        assert "org_id" not in {
            row[1] for row in conn.execute("PRAGMA table_info(secret_findings)")
        }
        assert conn.execute("SELECT id FROM secret_findings").fetchall() == [
            ("retained",)
        ]
