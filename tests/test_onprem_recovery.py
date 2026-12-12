"""Exercise the standalone recovery CLI using only synthetic local data."""

import hashlib
import json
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
            if "--json" in args:
                return json.loads(result.stdout)
            output = args[1] if args[0] == "drill" else args[-1]
            self.assertEqual(result.stdout.strip(), f"{args[0]} OK: {output}")
        else:
            self.assertEqual(result.stdout, "")
        return result.stderr

    def drill(self, *args, success=True):
        scratch = self.root / "private #1"
        scratch.mkdir(exist_ok=True)
        marker = scratch / "rehearsal.db"
        marker.write_bytes(b"unrelated")
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        result = self.cli(
            "drill",
            self.snapshot,
            "--work-dir",
            scratch,
            "--expect-rows",
            *args,
            success=success,
        )
        self.assertEqual(list(scratch.iterdir()), [marker])
        self.assertEqual(
            {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}, before
        )
        return result

    def test_drill_checks_snapshot_not_live_data_and_returns_receipt(self):
        with closing(sqlite3.connect(self.source)) as db:
            db.execute('CREATE TABLE "extra ""records" (id INTEGER)')
            self.cli("backup", self.source, self.snapshot)
            db.execute("DELETE FROM events")
            db.commit()
        self.drill("events", "1")
        receipt = self.drill(
            "events", "1", "--expect-rows", 'extra "records', "0", "--json"
        )
        self.assertEqual(
            receipt,
            {
                "command": "drill",
                "status": "ok",
                "sha256": self.checksum.read_text().strip(),
                "tables_checked": 2,
            },
        )
        error = self.drill(
            "events", "1", "--expect-rows", 'extra "records', "1", success=False
        )
        self.assertIn("row count mismatch", error)

    def test_drill_requires_existing_scratch_directory(self):
        self.cli("backup", self.source, self.snapshot)
        missing = self.root / "missing"
        self.cli(
            "drill",
            self.snapshot,
            "--work-dir",
            missing,
            "--expect-rows",
            "events",
            "1",
            success=False,
        )
        self.assertFalse(missing.exists())

    def test_drill_rejects_wrong_content_and_bad_expectations(self):
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("CREATE VIEW summary AS SELECT * FROM events")
        self.cli("backup", self.source, self.snapshot)
        for name, count, message in (
            ("events", "2", "row count mismatch"),
            ("missing", "0", "missing ordinary table"),
            ("summary", "1", "missing ordinary table"),
            ("events", "-1", "nonnegative integer"),
            ("events", "1.5", "nonnegative integer"),
        ):
            with self.subTest(name=name, count=count):
                self.assertIn(message, self.drill(name, count, "--json", success=False))
        error = self.drill("events", "1", "--expect-rows", "events", "1", success=False)
        self.assertIn("distinct table", error)

    def test_drill_rejects_orphan_rows_even_if_snapshot_verifies(self):
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("CREATE TABLE parents (id INTEGER PRIMARY KEY)")
            db.execute("CREATE TABLE children (parent INTEGER REFERENCES parents(id))")
            db.execute("INSERT INTO children VALUES (42)")
            db.commit()
        self.cli("backup", self.source, self.snapshot)
        self.cli("verify", self.snapshot)
        error = self.drill("children", "1", success=False)
        self.assertIn("foreign key violations", error)

    def test_drill_requires_business_tables_not_search_index_storage(self):
        with closing(sqlite3.connect(self.source)) as db:
            try:
                db.execute("CREATE VIRTUAL TABLE docs USING fts5(content)")
            except sqlite3.OperationalError as exc:
                if "no such module: fts5" in str(exc):
                    self.skipTest("SQLite lacks FTS5")
                raise
            db.execute("CREATE TABLE regular_data (id INTEGER PRIMARY KEY)")
            db.execute("INSERT INTO docs VALUES ('document')")
            db.commit()
            (n,) = db.execute("SELECT count(*) FROM docs_data").fetchone()
        self.cli("backup", self.source, self.snapshot)
        self.drill("regular_data", "0", "--expect-rows", "events", "1")
        for table, count in (
            ("docs_data", str(n)),
            ("docs", "1"),
            ("sqlite_schema", "0"),
        ):
            with self.subTest(table=table):
                error = self.drill(table, count, "--json", success=False)
                self.assertIn("missing ordinary table", error)

    def test_drill_requires_valid_snapshot_and_checksum(self):
        self.cli("backup", self.source, self.snapshot)
        self.checksum.write_text("0" * 64 + "\n")
        self.assertIn("SHA-256 mismatch", self.drill("events", "1", success=False))
        self.snapshot.write_bytes(b"corrupted")
        self.checksum.write_text(hashlib.sha256(b"corrupted").hexdigest() + "\n")
        self.drill("events", "1", success=False)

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
