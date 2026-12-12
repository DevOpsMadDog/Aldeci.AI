"""Exercise the standalone recovery CLI using only synthetic local data."""

import hashlib
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/onprem/sqlite_recovery.py"


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "metadata #1.db"
        self.snapshot = self.root / "saved.db"
        self.checksum = self.root / "saved.db.sha256"
        self.destination = self.root / "new.db"
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("CREATE TABLE events (name TEXT NOT NULL)")
            db.execute("INSERT INTO events VALUES ('first')")
            db.commit()

    def cli(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0 if success else 1, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if success:
            self.assertEqual(result.stdout.strip(), f"{args[0]} OK: {args[-1]}")
        return result.stderr

    def test_live_wal_snapshot_includes_only_committed_rows(self):
        with closing(sqlite3.connect(self.source)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
            db.execute("PRAGMA wal_autocheckpoint=0")
            db.execute("INSERT INTO events VALUES ('committed')")
            db.commit()
            db.execute("INSERT INTO events VALUES ('pending')")
            self.assertGreater(Path(str(self.source) + "-wal").stat().st_size, 0)
            self.cli("backup", self.source, self.snapshot)
            db.commit()
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
        self.source.unlink()
        expected = hashlib.sha256(self.snapshot.read_bytes()).hexdigest()
        self.assertEqual(self.checksum.read_text(), expected + "\n")
        self.cli("verify", self.snapshot)
        self.cli("restore", self.snapshot, self.destination)
        self.assertEqual(self.destination.read_bytes(), self.snapshot.read_bytes())
        with closing(sqlite3.connect(self.destination)) as restored:
            self.assertEqual(
                restored.execute("SELECT name FROM events ORDER BY rowid").fetchall(),
                [("first",), ("committed",)],
            )
            restored.execute("DELETE FROM events")
            restored.commit()
        self.cli("verify", self.snapshot)

    def test_missing_source_is_not_created(self):
        self.source.unlink()
        self.cli("backup", self.source, self.snapshot, success=False)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_source_leaves_no_snapshot(self):
        for contents in (b"", b"not SQLite"):
            self.source.write_bytes(contents)
            self.cli("backup", self.source, self.snapshot, success=False)
            self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_missing_snapshot_or_checksum(self):
        for missing in (self.snapshot, self.checksum):
            self.cli("backup", self.source, self.snapshot)
            missing.unlink()
            self.cli("verify", self.snapshot, success=False)
            self.cli("restore", self.snapshot, self.destination, success=False)
            self.assertFalse(self.destination.exists())
            self.snapshot.unlink(missing_ok=True)
            self.checksum.unlink(missing_ok=True)

    def test_corruption_fails_even_with_recomputed_checksum(self):
        self.cli("backup", self.source, self.snapshot)
        self.snapshot.write_bytes(b"corrupted")
        error = self.cli("verify", self.snapshot, success=False)
        self.assertIn("SHA-256 mismatch", error)
        self.cli("restore", self.snapshot, self.destination, success=False)
        self.assertFalse(self.destination.exists())
        self.checksum.write_text(hashlib.sha256(b"corrupted").hexdigest() + "\n")
        error = self.cli("verify", self.snapshot, success=False)
        self.assertNotIn("SHA-256 mismatch", error)
        self.cli("restore", self.snapshot, self.destination, success=False)
        self.assertFalse(self.destination.exists())

    def test_never_overwrite_snapshot_checksum_or_restore_target(self):
        for existing in (self.snapshot, self.checksum):
            existing.write_bytes(b"keep")
            self.cli("backup", self.source, self.snapshot, success=False)
            self.assertEqual(existing.read_bytes(), b"keep")
            existing.unlink()
        self.cli("backup", self.source, self.snapshot)
        for suffix in ("", "-wal", "-shm", "-journal"):
            existing = Path(str(self.destination) + suffix)
            existing.write_bytes(b"keep")
            self.cli("restore", self.snapshot, self.destination, success=False)
            self.assertEqual(existing.read_bytes(), b"keep")
            existing.unlink()
            self.assertFalse(self.destination.exists())


if __name__ == "__main__":
    unittest.main()
