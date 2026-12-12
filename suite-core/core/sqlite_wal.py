"""Open SQLite files safely when several processes enable WAL at startup."""

import math
import sqlite3
from pathlib import Path
from time import monotonic, sleep


def connect_wal(database: str | Path, *, timeout: float = 5.0) -> sqlite3.Connection:
    """Return an open WAL connection, or raise without leaking the handle.

    SQLite can reject a journal-mode lock upgrade immediately, even with a
    busy handler. Use one bounded retry budget for that operation only, then
    restore the normal busy timeout for the caller's queries.
    """
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError("timeout must be finite and non-negative")

    conn = sqlite3.connect(str(database), timeout=0)
    try:
        deadline = monotonic() + timeout
        delay = 0.005
        while True:
            try:
                mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()
                break
            except sqlite3.OperationalError as exc:
                # Extended result codes retain the primary code in the low byte.
                if getattr(exc, "sqlite_errorcode", 0) & 0xFF != sqlite3.SQLITE_BUSY:
                    raise
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise
                sleep(min(delay, remaining))
                if monotonic() >= deadline:
                    raise
                delay = min(delay * 2, 0.1)

        if not mode or mode[0].lower() != "wal":
            raise sqlite3.OperationalError("SQLite did not enable WAL journal mode")
        conn.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}").fetchone()
        return conn
    except BaseException:
        conn.close()
        raise
