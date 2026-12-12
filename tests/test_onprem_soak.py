"""Simulated clocks and diagnostics only. These fixtures are NOT site evidence."""

import hashlib
import importlib.util
import io
import json
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/onprem/soak.py"
SPEC = importlib.util.spec_from_file_location("aldeci_soak", SCRIPT)
soak = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(soak)
DIGEST = "abcd" * 16


class Clock:
    def __init__(self):
        self.ns = 0
        self.calls = 0
        self.delay = 0
        self.jump = 0

    def time_ns(self):
        return 1_700_000_000_000_000_000 + self.ns + self.jump

    def monotonic_ns(self):
        return self.ns

    def sleep(self, seconds):
        self.ns += round(seconds * 1_000_000_000) + self.delay

    def healthy(self, interval):
        self.calls += 1
        self.ns += 250_000_000
        return True


class SoakTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(root) / "test.jsonl"
        self.clock = Clock()
        self.enterContext(patch.object(soak, "time", self.clock))
        self.enterContext(patch.object(soak.os, "fsync", lambda fd: None))
        self.enterContext(patch.object(soak, "diagnostic", self.clock.healthy))

    def cli(self, command, *opts, code=0, digest=DIGEST):
        args = [command, str(self.path), "--sha256", digest, *opts]
        with redirect_stdout(io.StringIO()) as output:
            actual = soak.main(args)
        self.assertEqual(actual, code, output.getvalue())
        return json.loads(output.getvalue())

    def test_full_run_includes_endpoints_and_does_not_drift(self):
        self.assertEqual(self.cli("record")["samples"], 4321)
        self.assertEqual(self.clock.calls, 4321)
        self.assertEqual(self.clock.ns, 72 * 3600 * 10**9 + 250_000_000)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertLess(self.path.stat().st_size, 512 * 1024)
        self.assertEqual(self.cli("check")["status"], "pass")
        self.cli("check", digest="f" * 64, code=2)
        self.assertEqual(self.clock.calls, 4321)

    def test_short_or_nonstandard_cadence_is_never_accepted(self):
        for hours, interval in [(1, 60), (72, 300), (72, 59)]:
            self.cli("record", "--hours", str(hours), "--interval", str(interval))
            self.cli("check", code=1)
            self.path.unlink()

    def test_invalid_options_create_nothing(self):
        for flag, value in [
            ("--hours", "0"),
            ("--hours", "1.5"),
            ("--hours", "169"),
            ("--interval", "9"),
            ("--interval", "301"),
            ("--sha256", DIGEST),
        ]:
            self.cli("record", flag, value, code=2)
        for value in ("abcd", "g" * 64, DIGEST.upper()):
            self.cli("record", code=2, digest=value)
        self.assertFalse(self.path.exists())

    def test_no_overwrite_or_resume_after_interruption(self):
        with patch.object(soak, "diagnostic", side_effect=[True, KeyboardInterrupt]):
            self.cli("record", code=1)
        saved = self.path.read_bytes()
        self.assertEqual(self.cli("check", code=1)["status"], "incomplete")
        self.cli("record", code=2)
        self.assertEqual(self.path.read_bytes(), saved)
        self.path.unlink()
        self.path.symlink_to("missing")
        self.cli("record", code=2)
        self.cli("check", code=2)
        self.assertFalse(self.path.exists())

    def test_failed_report_or_late_wakeup_stops_without_backfilling(self):
        with patch.object(soak, "diagnostic", side_effect=[True, False]):
            self.assertEqual(self.cli("record", code=1)["samples"], 2)
        self.cli("check", code=1)
        self.path.unlink()
        self.clock.delay = 60 * 10**9
        self.assertEqual(self.cli("record", code=1)["samples"], 2)
        self.assertEqual(self.clock.calls, 1)
        self.cli("check", code=1)

    def test_wall_jump_and_final_report_failure(self):
        def jump(interval):
            self.clock.jump += 60 * 10**9
            return True

        with patch.object(soak, "diagnostic", jump):
            self.assertEqual(self.cli("record", code=1)["samples"], 2)
        self.assertEqual(self.cli("check", code=1)["status"], "failed")
        self.path.unlink()
        with patch.object(soak, "diagnostic", side_effect=[True] * 12 + [False]):
            self.cli("record", "--hours", "1", "--interval", "300", code=1)
        self.assertEqual(self.cli("check", code=1)["status"], "failed")

    def test_malformed_or_truncated_data(self):
        self.cli("record", "--hours", "1")
        lines = self.path.read_bytes().splitlines(keepends=True)
        for invalid in [
            lines[:-1] + [lines[-1][:-1]],
            lines + [lines[-1]],
            lines[:2] + lines[1:],
            lines[:2] + lines[3:],
            [lines[0], lines[1].replace(b"{", b'{"seq":0,')],
            [lines[0], b"x" * 257],
            [lines[0], b"\xff\n"],
            [lines[0], b"[]\n"],
            [lines[0].replace(b'"hours":1', b'"hours":true')],
            lines[:-1] + [lines[-1].replace(b'"sha256":"', b'"sha256":"0')],
        ]:
            self.path.write_bytes(b"".join(invalid))
            self.cli("check", code=2)
        self.path.write_bytes(b"".join(lines[:-1]))
        self.assertEqual(self.cli("check", code=1)["status"], "incomplete")

    def test_resealed_log_still_requires_valid_times_and_successful_reports(self):
        self.cli("record")
        lines = self.path.read_bytes().splitlines(keepends=True)
        second = json.loads(lines[2])
        for key, value, code in [
            ("seq", True, 2),
            ("utc_ms", "invalid", 2),
            ("utc_ms", self.clock.time_ns() // 1_000_000 + 1, 2),
            ("utc_ms", second["utc_ms"] - 60000, 2),
            ("elapsed_ms", -1, 2),
            ("ok", 1, 2),
            ("ok", False, 1),
            ("utc_ms", second["utc_ms"] + 3000, 1),
            ("elapsed_ms", 63000, 1),
        ]:
            lines[2] = soak.encoded({**second, key: value})
            content = b"".join(lines[:-1])
            footer = dict(samples=4321, sha256=hashlib.sha256(content).hexdigest())
            self.path.write_bytes(content + soak.encoded(footer))
            self.cli("check", code=code)


class ReporterTest(unittest.TestCase):
    def test_checked_local_subprocess_with_timeout_and_no_payload(self):
        with patch.object(soak.subprocess, "run") as run:
            self.assertTrue(soak.diagnostic(60))
            self.assertEqual(
                run.call_args.args[0][-1], str(SCRIPT.with_name("health_report.py"))
            )
            options = run.call_args.kwargs
            self.assertTrue(options["check"])
            self.assertEqual(options["timeout"], 30)
            self.assertEqual(options["stdout"], subprocess.DEVNULL)
            self.assertEqual(options["stderr"], subprocess.DEVNULL)
            self.assertEqual(set(options["env"]), {"PATH"})
            for failure in (
                subprocess.TimeoutExpired("report", 10),
                subprocess.CalledProcessError(1, "report"),
                FileNotFoundError(),
            ):
                run.side_effect = failure
                self.assertFalse(soak.diagnostic(10))


if __name__ == "__main__":
    unittest.main()
