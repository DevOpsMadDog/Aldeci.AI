"""Operator-initiated, single-use local account setup. No default login."""

import ipaddress
import os
import sys
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone

from core.user_db import UserDB
from fastapi import HTTPException

_STARTED = time.time()


def _isolated(origin: str) -> bool:
    return (
        os.getenv("FIXOPS_AIRGAP_MODE") == "enforced"
        and os.getenv("FIXOPS_ALLOWED_ORIGINS") == origin
    )


def _configured(db) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_first_login'"
        ).fetchone()
    )


def provisioned(store: UserDB, user_id: str) -> bool:
    """Never turn an unrelated, pre-existing non-email name into a login."""
    with closing(store._get_connection()) as db:
        return _configured(db) and bool(
            db.execute(
                "SELECT 1 FROM local_first_login WHERE id=1 AND consumed=1 AND user_id=?",
                (user_id,),
            ).fetchone()
        )


def prepare(store: UserDB, peer: str, port: int = 8000) -> None:
    """Called by the local launcher, never by a request or application startup."""
    if not ipaddress.IPv4Address(peer).is_private or not 1 <= port <= 65535:
        raise ValueError("Expected a local bridge address and port.")
    origin = f"http://127.0.0.1:{port}"
    if not _isolated(origin):
        raise ValueError("First login requires the isolated local profile.")
    with closing(store._get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise ValueError("First login requires an empty account store.")
        db.execute(
            """CREATE TABLE IF NOT EXISTS local_first_login (
                   id INTEGER PRIMARY KEY CHECK(id=1),
                   peer TEXT NOT NULL, origin TEXT NOT NULL,
                   verifier TEXT, expires REAL NOT NULL, consumed INTEGER NOT NULL,
                   user_id TEXT
               )"""
        )
        previous = db.execute("SELECT consumed FROM local_first_login").fetchone()
        if previous and previous["consumed"]:
            raise ValueError("First login has already been completed.")
        # This verifier cannot authenticate a user. There is no user account
        # until a separate, strong password has been chosen on the host.
        db.execute(
            """INSERT OR REPLACE INTO local_first_login
               (id, peer, origin, verifier, expires, consumed) VALUES(1, ?, ?, ?, ?, 0)""",
            (peer, origin, store.hash_password("admin"), time.time() + 600),
        )


def activate(store: UserDB, request, password: str, replacement: str | None) -> bool:
    """Return False on an ordinary login failure. Never mint a session here."""
    if not request.client or len(password.encode()) > 72:
        return False
    with closing(store._get_connection()) as db, db:
        if not _configured(db):
            return False
        row = db.execute(
            "SELECT * FROM local_first_login WHERE id=1 AND consumed=0"
        ).fetchone()
        if (
            not row
            or not _isolated(row["origin"])
            or row["expires"] - 600 < _STARTED
            or row["expires"] - 600 > time.time()
            or row["expires"] <= time.time()
            or request.client.host != row["peer"]
            or request.headers.get("origin") != row["origin"]
            or request.headers.get("host") != row["origin"].split("://", 1)[1]
            or any(
                h in ("forwarded", "x-real-ip") or h.startswith("x-forwarded-")
                for h in request.headers
            )
            or db.execute("SELECT 1 FROM users LIMIT 1").fetchone()
            or not store.verify_password(password, row["verifier"])
        ):
            return False
        if replacement is None:
            raise HTTPException(428, "Choose a new local administrator password.")
        if len(replacement.strip()) < 12 or len(replacement.encode()) > 72:
            raise HTTPException(
                422, "Use at least 12 characters and at most 72 UTF-8 bytes."
            )
        verifier = store.hash_password(replacement)
        now = datetime.now(timezone.utc).isoformat()
        user_id = str(uuid.uuid4())
        # Recheck after hashing. Two tabs cannot both create or overwrite the
        # account, and rearming the window invalidates in-flight attempts.
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return False
        claimed = db.execute(
            """UPDATE local_first_login SET consumed=1, verifier=NULL, expires=0, user_id=?
               WHERE id=1 AND consumed=0 AND verifier=? AND expires>?""",
            (user_id, row["verifier"], time.time()),
        )
        if not claimed.rowcount:
            return False
        db.execute(
            """INSERT INTO users
               (id, email, password_hash, first_name, last_name, role, status,
                created_at, updated_at, org_id)
               VALUES (?, 'admin', ?, 'Local', 'Administrator', 'admin', 'active',
                       ?, ?, 'default')""",
            (user_id, verifier, now, now),
        )
        return True


if __name__ == "__main__":
    if (
        len(sys.argv) != 2
        or os.getenv("FIXOPS_AIRGAP_MODE") != "enforced"
        or os.getenv("FIXOPS_ALLOWED_ORIGINS") != "http://127.0.0.1:8000"
    ):
        sys.exit("Use the isolated local launcher for first login.")
    try:
        prepare(UserDB(), sys.argv[1])
    except ValueError as exc:
        sys.exit(str(exc))
    print("Local first login is available for ten minutes. A new password is required.")
