"""Record local health checks or validate a completed 72-hour ALDECI soak.

The release digest is an operator label, not an inspection of the running image.
The closing checksum detects accidental edits, not deliberate fabrication.
"""

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

REPORT = Path(__file__).resolve().with_name("health_report.py")
SCHEMA = "aldeci.soak.v1"
MAX_HOURS = 168
LINE_LIMIT = 256
TOLERANCE_MS = 2000
MIN_UTC_MS = 946684800000  # 2000-01-01 UTC


def require(condition):
    if not condition:
        raise ValueError


def wall_ms():
    return time.time_ns() // 1_000_000


def diagnostic(interval):
    # The kit's reporter exits zero only if every diagnostic passed.
    try:
        subprocess.run(
            [sys.executable, "-I", str(REPORT)],
            env={"PATH": os.environ.get("PATH", os.defpath)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=min(30, interval),
            check=True,
        )
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def encoded(row):
    return (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode()


def read_row(stream):
    raw = stream.readline(LINE_LIMIT + 1)
    if not raw:
        return None
    require(len(raw) <= LINE_LIMIT)
    row = json.loads(raw)
    # Require the exact writer format, including unique keys and final newline.
    require(type(row) is dict and encoded(row) == raw)
    return row


def sample_count(hours, interval):
    require(type(hours) is int and 1 <= hours <= MAX_HOURS)
    require(type(interval) is int and 10 <= interval <= 300)
    # Include t=0 and the first full interval at or after the requested end.
    return 1 + (hours * 3600 + interval - 1) // interval


def on_time(elapsed, wall_delta, due, gap_error):
    return (
        due <= elapsed <= due + TOLERANCE_MS
        and abs(wall_delta - elapsed) <= TOLERANCE_MS
        and abs(wall_delta - due) <= TOLERANCE_MS
        and abs(gap_error) <= TOLERANCE_MS
    )


def write_row(stream, row, checksum=None):
    raw = encoded(row)
    stream.write(raw)
    stream.flush()
    os.fsync(stream.fileno())
    if checksum is not None:
        checksum.update(raw)


def record(path, digest, hours, interval):
    count = sample_count(hours, interval)
    checksum = hashlib.sha256()
    header = dict(schema=SCHEMA, release_sha256=digest, hours=hours, interval=interval)
    with open(path, "xb", opener=lambda p, f: os.open(p, f, 0o600)) as stream:
        write_row(stream, header, checksum)
        start = time.monotonic_ns()
        epoch = wall_ms()
        previous = epoch - interval * 1000
        for seq in range(count):
            due = seq * interval * 1000
            deadline = start + due * 1_000_000
            while (remaining := deadline - time.monotonic_ns()) > 0:
                time.sleep(remaining / 1_000_000_000)
            # A small wall-clock lag must not shorten the last interval.
            if seq == count - 1:
                lag = epoch + due - wall_ms()
                if 0 < lag <= TOLERANCE_MS:
                    time.sleep(lag / 1000)
            elapsed = (time.monotonic_ns() - start) // 1_000_000 if seq else 0
            now = wall_ms() if seq else epoch
            gap_error = now - previous - interval * 1000
            timely = on_time(elapsed, now - epoch, due, gap_error)
            previous = now
            ok = timely and diagnostic(interval)
            row = dict(seq=seq, utc_ms=now, elapsed_ms=elapsed, ok=ok)
            write_row(stream, row, checksum)
            if not ok or (seq == count - 1 and now - epoch < due):
                return 1, {"status": "failed", "samples": seq + 1}
        write_row(stream, dict(samples=count, sha256=checksum.hexdigest()))
    return 0, {"status": "recorded", "samples": count}


def read_only(path, flags):
    return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)


def check(path, digest):
    checksum = hashlib.sha256()
    with open(path, "rb", opener=read_only) as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode))
        header = read_row(stream)
        require(
            header
            and header.keys() == {"schema", "release_sha256", "hours", "interval"}
        )
        require(header["schema"] == SCHEMA and header["release_sha256"] == digest)
        hours, interval = header["hours"], header["interval"]
        count = sample_count(hours, interval)
        checksum.update(encoded(header))
        passed = True
        previous = previous_elapsed = 0
        for seq in range(count):
            row = read_row(stream)
            if row is None:
                status = "incomplete" if passed else "failed"
                return 1, {"status": status, "samples": seq}
            require(row.keys() == {"seq", "utc_ms", "elapsed_ms", "ok"})
            require(type(row["seq"]) is int and row["seq"] == seq)
            require(type(row["ok"]) is bool)
            now, elapsed = row["utc_ms"], row["elapsed_ms"]
            require(type(now) is int and MIN_UTC_MS <= now <= wall_ms())
            require(type(elapsed) is int and elapsed >= 0)
            if seq == 0:
                require(elapsed == 0)
                epoch = now
                previous = epoch - interval * 1000
            else:
                require(now > previous and elapsed > previous_elapsed)
            due = seq * interval * 1000
            gap_error = now - previous - interval * 1000
            passed &= row["ok"] and on_time(elapsed, now - epoch, due, gap_error)
            previous, previous_elapsed = now, elapsed
            checksum.update(encoded(row))
        footer = read_row(stream)
        if footer is None:
            status = "incomplete" if passed else "failed"
            return 1, {"status": status, "samples": count}
        require(type(footer.get("samples")) is int)
        require(footer == dict(samples=count, sha256=checksum.hexdigest()))
        require(not stream.read(1))
    passed &= now - epoch >= due and hours >= 72 and interval == 60
    return int(not passed), {"status": "pass" if passed else "failed", "samples": count}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("record", "check"):
        sub = commands.add_parser(command, allow_abbrev=False)
        sub.add_argument("path", type=Path)
        sub.add_argument(
            "--sha256", required=True, action="append", help="approved release SHA-256"
        )
        if command == "record":
            sub.add_argument("--hours", type=int, action="append", help="1-168 (72)")
            sub.add_argument(
                "--interval", type=int, action="append", help="10-300 seconds (60)"
            )
    try:
        args = parser.parse_args(argv)
        (digest,) = args.sha256
        require(re.fullmatch("[0-9a-f]{64}", digest))
        if args.command == "record":
            (hours,) = args.hours or [72]
            (interval,) = args.interval or [60]
            code, result = record(args.path, digest, hours, interval)
        else:
            code, result = check(args.path, digest)
    except KeyboardInterrupt:
        code, result = 1, {"status": "interrupted"}
    except (OSError, ValueError, RecursionError):
        code, result = 2, {"status": "invalid"}
    print(json.dumps(result, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
