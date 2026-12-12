"""ALDECI: snapshot, verify or restore one local SQLite metadata database."""

import argparse
import hashlib
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

JOURNALS = ("-wal", "-shm", "-journal")


def sidecar(path: Path) -> Path:
    return Path(str(path) + ".sha256")


def sync_path(path: Path) -> None:
    """Flush a staged file or its published directory entry on the Linux host."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def check_path(path: Path, *, new: bool) -> None:
    if path.name.endswith(JOURNALS):
        raise ValueError(f"not a database filename: {path}")
    for suffix in (("",) if new else ()) + JOURNALS:
        if os.path.lexists(str(path) + suffix):
            raise FileExistsError(f"refusing existing file: {path}{suffix}")


def digest(path: Path) -> bytes:
    with path.open("rb") as stream:
        return (hashlib.file_digest(stream, "sha256").hexdigest() + "\n").encode()


def check_integrity(path: Path) -> None:
    # Only for standalone, inactive copies. Never ignore the live source's WAL.
    if not path.is_file() or not path.stat().st_size:
        raise ValueError(f"missing or empty database: {path}")
    uri = path.absolute().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError(f"SQLite integrity check failed: {path}")


def verify(snapshot: Path) -> bytes:
    check_path(snapshot, new=False)
    expected = sidecar(snapshot).read_bytes()
    if digest(snapshot) != expected:
        raise ValueError(f"SHA-256 mismatch: {snapshot}")
    check_integrity(snapshot)
    return expected


def backup(source: Path, snapshot: Path) -> None:
    if not source.is_file() or not source.stat().st_size:
        raise ValueError(f"missing or empty source database: {source}")
    check_path(snapshot, new=True)
    checksum = sidecar(snapshot)
    if os.path.lexists(checksum):
        raise FileExistsError(f"refusing existing file: {checksum}")
    with TemporaryDirectory(dir=snapshot.parent) as work:
        staged = Path(work) / "snapshot"
        staged.touch(mode=0o600)
        uri = source.absolute().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as live:
            with closing(sqlite3.connect(staged)) as copy:
                live.backup(copy, pages=256)
                # Make the snapshot self-contained even when the source uses WAL.
                copy.execute("PRAGMA journal_mode=DELETE").fetchone()
        check_integrity(staged)
        staged_hash = sidecar(staged)
        staged_hash.touch(mode=0o600)
        staged_hash.write_bytes(digest(staged))
        sync_path(staged)
        sync_path(staged_hash)
        # Hard links publish complete files without replacing a concurrent output.
        os.link(staged_hash, checksum)
        try:
            os.link(staged, snapshot)
        except OSError:
            checksum.unlink()
            raise
    sync_path(snapshot.parent)


def restore(snapshot: Path, destination: Path) -> None:
    check_path(destination, new=True)
    expected = verify(snapshot)
    with TemporaryDirectory(dir=destination.parent) as work:
        staged = Path(work) / "restored"
        staged.touch(mode=0o600)
        shutil.copyfile(snapshot, staged)
        if digest(staged) != expected:
            raise ValueError("restored copy does not match the verified snapshot")
        check_integrity(staged)
        sync_path(staged)
        os.link(staged, destination)
    sync_path(destination.parent)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    save = commands.add_parser("backup", help="create a new snapshot and SHA-256")
    save.add_argument("source", type=Path)
    save.add_argument("snapshot", type=Path)
    check = commands.add_parser("verify", help="check SHA-256 and SQLite integrity")
    check.add_argument("snapshot", type=Path)
    recover = commands.add_parser("restore", help="restore to a new file only")
    recover.add_argument("snapshot", type=Path)
    recover.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "backup":
            backup(args.source, args.snapshot)
        elif args.command == "restore":
            restore(args.snapshot, args.destination)
        else:
            verify(args.snapshot)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"{args.command} failed: {error}\n")
    output = args.destination if args.command == "restore" else args.snapshot
    print(f"{args.command} OK: {output}")


if __name__ == "__main__":
    main()
