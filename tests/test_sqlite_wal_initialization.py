"""Regression coverage for competing SQLite journal-mode upgrades."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier, Event
from time import monotonic, sleep
from unittest.mock import Mock

import pytest
from core import sqlite_wal


def test_wal_waits_for_competing_writer(tmp_path, monkeypatch):
    path = tmp_path / "shared.db"
    retrying = Event()

    def observe_retry(delay):
        retrying.set()
        sleep(delay)

    monkeypatch.setattr(sqlite_wal, "sleep", observe_retry)

    def open_database():
        with closing(sqlite_wal.connect_wal(path)) as conn:
            assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert conn.execute("PRAGMA busy_timeout").fetchone() == (5000,)
            return conn.execute("SELECT value FROM records").fetchall()

    with closing(sqlite3.connect(path)) as writer, ThreadPoolExecutor(1) as pool:
        writer.execute("CREATE TABLE records (value TEXT)")
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO records VALUES ('kept')")
        result = pool.submit(open_database)
        try:
            assert retrying.wait(timeout=2)
        finally:
            writer.commit()
        assert result.result(timeout=2) == [("kept",)]


def test_concurrent_first_opens(tmp_path):
    path = tmp_path / "first.db"
    ready = Barrier(8)

    def boot(worker):
        ready.wait(timeout=3)
        with closing(sqlite_wal.connect_wal(path)) as conn, conn:
            assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            conn.execute("CREATE TABLE IF NOT EXISTS workers (id INTEGER PRIMARY KEY)")
            conn.execute("INSERT INTO workers VALUES (?)", (worker,))

    with ThreadPoolExecutor(ready.parties) as pool:
        list(pool.map(boot, range(ready.parties)))

    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert conn.execute("SELECT id FROM workers ORDER BY id").fetchall() == [
            (i,) for i in range(ready.parties)
        ]


@pytest.mark.parametrize("timeout", [0.0, 0.05])
def test_wal_timeout_preserves_busy_error_and_closes_connection(
    tmp_path, monkeypatch, timeout
):
    path = tmp_path / "busy.db"
    connect = sqlite3.connect
    opened = []

    def capture(*args, **kwargs):
        opened.append(connect(*args, **kwargs))
        return opened[-1]

    with closing(connect(path)) as writer:
        writer.execute("CREATE TABLE records (value TEXT)")
        writer.execute("BEGIN IMMEDIATE")
        monkeypatch.setattr(sqlite_wal.sqlite3, "connect", capture)
        started = monotonic()
        with pytest.raises(sqlite3.OperationalError) as error:
            sqlite_wal.connect_wal(path, timeout=timeout)
        assert error.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
        assert timeout <= monotonic() - started < 1
        assert len(opened) == 1
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            opened[0].execute("SELECT 1")


def test_unrelated_operational_error_is_not_retried(monkeypatch, tmp_path):
    conn = Mock()
    conn.execute.side_effect = sqlite3.OperationalError("read-only database")
    monkeypatch.setattr(sqlite_wal.sqlite3, "connect", lambda *a, **kw: conn)
    with pytest.raises(sqlite3.OperationalError, match="read-only database"):
        sqlite_wal.connect_wal(tmp_path / "readonly.db")
    conn.execute.assert_called_once_with("PRAGMA journal_mode=WAL")
    conn.close.assert_called_once_with()


def test_wal_refusal_is_not_silently_accepted():
    # In-memory SQLite returns "memory" instead of raising on the WAL request.
    with pytest.raises(sqlite3.OperationalError, match="did not enable WAL"):
        sqlite_wal.connect_wal(":memory:")


@pytest.mark.parametrize(
    ("seconds", "milliseconds"), [(0, 0), (0.125, 125), (2147483.647, 2147483647)]
)
def test_busy_timeout_is_preserved_at_supported_limits(tmp_path, seconds, milliseconds):
    with closing(sqlite_wal.connect_wal(tmp_path / "limits.db", timeout=seconds)) as db:
        assert db.execute("PRAGMA busy_timeout").fetchone() == (milliseconds,)


@pytest.mark.parametrize(
    "timeout", [-1, float("inf"), float("nan"), 2147483.648, 1e308, 10**500]
)
def test_invalid_retry_budgets_are_rejected_before_open(tmp_path, timeout):
    path = tmp_path / "invalid.db"
    with pytest.raises(ValueError, match="finite and non-negative"):
        sqlite_wal.connect_wal(path, timeout=timeout)
    assert not path.exists()
