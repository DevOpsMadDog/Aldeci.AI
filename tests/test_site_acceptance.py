"""Exercise the offline CLI with synthetic attestations in temporary files."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/onprem/site_acceptance.py"
CONTRACT = SCRIPT.with_name("site_checks.json")
DIGEST = "a1" * 32
BLANK = {"status": "pending", "owner": "", "evidence_ref": "", "date": ""}


class SiteAcceptanceTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.path = self.root / "private-site.json"
        self.contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
        self.blank = self.invoke(0, "init", "--sha256", DIGEST)

    def invoke(self, code, *args, script=SCRIPT):
        result = subprocess.run(
            [sys.executable, "-I", "-S", str(script), *args],
            cwd=self.root,
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stderr, b"")
        output = json.loads(result.stdout)
        if code == 2:
            self.assertEqual(output, {"status": "invalid"})
        return output

    def check(self, data, code=2, digest=DIGEST):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.path.write_bytes(raw)
        result = self.invoke(code, "check", str(self.path), "--sha256", digest)
        self.assertEqual(self.path.read_bytes(), raw)
        return result

    def completed(self):
        document = deepcopy(self.blank)
        for index, row in enumerate(document["checks"]):
            row.update(
                status="pass",
                owner="private.owner",
                evidence_ref=f"EV-{index + 1:04d}",
                date=date.today().isoformat(),
            )
        return document

    def test_blank_and_partially_assigned_documents(self):
        self.assertEqual(len(self.contract), 11)
        self.assertEqual(
            self.blank,
            {
                "schema": "aldeci.site-acceptance.v1",
                "release_sha256": DIGEST,
                "checks": [{**row, **BLANK} for row in self.contract],
            },
        )
        expected = {
            "status": "incomplete",
            "counts": {"pass": 0, "fail": 0, "pending": 11},
            "pending": [item["id"] for item in self.contract],
            "failed": [],
        }
        self.assertEqual(self.check(self.blank, 1), expected)
        self.blank["checks"][0]["owner"] = "private.owner"
        self.assertEqual(self.check(self.blank, 1), expected)

    def test_reordered_completed_failed_and_mixed_do_not_echo_evidence(self):
        doc = self.completed()
        doc["checks"].reverse()
        self.assertEqual(
            self.check(doc, 0),
            {
                "status": "attestation_complete",
                "counts": {"pass": 11, "fail": 0, "pending": 0},
                "pending": [],
                "failed": [],
            },
        )
        first, second = doc["checks"][:2]
        first["status"] = "fail"
        expected = {
            "status": "incomplete",
            "counts": {"pass": 10, "fail": 1, "pending": 0},
            "pending": [],
            "failed": [first["id"]],
        }
        self.assertEqual(self.check(doc, 1), expected)
        second.update(BLANK)
        expected.update(
            counts={"pass": 9, "fail": 1, "pending": 1}, pending=[second["id"]]
        )
        self.assertEqual(self.check(doc, 1), expected)

    def test_checklist_text_membership_and_shape_are_fixed(self):
        for field in ("id", "check", "pass_when", "retain", "extra"):
            with self.subTest(field=field):
                doc = self.completed()
                doc["checks"][0][field] = "private"
                self.check(doc)
        for field in self.blank["checks"][0]:
            with self.subTest(field=field):
                doc = self.completed()
                del doc["checks"][0][field]
                self.check(doc)
        items = self.blank["checks"]
        for bad in (
            items[:-1],
            items + items[:1],
            items[1:] + items[1:2],
            {},
            [None] * 11,
        ):
            self.check(dict(self.blank, checks=bad))
        self.check(dict(self.blank, schema="wrong"))
        self.check(dict(self.blank, extra="private"))
        self.check(dict(self.blank, release_sha256=None))
        self.check(self.completed(), digest="b" * 64)

    def test_owner_evidence_date_and_status_validation(self):
        # The CLI runs in separate processes, potentially across local midnight.
        future_date = date.max.isoformat()
        for key, bad_values in {
            "status": [True, "PASS", "approved", None, []],
            "owner": [12, " ", "TBD", "user@example", "x" * 49],
            "evidence_ref": [
                False,
                "EV-0002",
                "EV-1",
                "../private",
                "https://private",
                "EV-0123\n",
            ],
            "date": [
                None,
                "2025-02-29",
                "20240120",
                "2024-1-01",
                "2024-01-01T00:00:00",
                future_date,
            ],
        }.items():
            for bad in bad_values:
                with self.subTest(field=key, value=bad):
                    doc = self.completed()
                    doc["checks"][0][key] = bad
                    self.check(doc)
        for status in ("pass", "fail"):
            for key in ("owner", "evidence_ref", "date"):
                doc = self.completed()
                doc["checks"][0].update(status=status, **{key: ""})
                self.check(doc)
        self.blank["checks"][0]["date"] = future_date
        self.check(self.blank)

    def test_invalid_files_and_arguments_do_not_log_input(self):
        raw = json.dumps(self.blank).encode()
        for bad in (
            b"",
            b"\xff",
            b"[" * 4000,
            b" " * 131072 + raw,
            raw + b"private",
            b'{"schema":"private",' + raw[1:],
            raw.replace(b'"owner":', b'"owner":"private","owner":', 1),
        ):
            self.check(bad)
        for args in (
            [],
            ["init", "--sha256", "private"],
            ["init", "--sha256", "A" * 64],
            ["init", "--sha256", DIGEST, "--sha256", DIGEST],
            ["check", str(self.path)],
            ["check", "private-missing-file", "--sha256", DIGEST],
            ["check", str(self.root), "--sha256", DIGEST],
        ):
            self.invoke(2, *args)

    def test_missing_or_malformed_kit_contract_is_invalid(self):
        script = self.root / SCRIPT.name
        shutil.copyfile(SCRIPT, script)
        self.invoke(2, "init", "--sha256", DIGEST, script=script)
        rows = self.contract
        for bad in (
            rows[:-1],
            rows[1:] + rows[1:2],
            [dict(rows[0], retain=42), *rows[1:]],
            [dict(rows[0], status="pending"), *rows[1:]],
            [dict(rows[0], check=" "), *rows[1:]],
        ):
            (self.root / CONTRACT.name).write_text(json.dumps(bad), encoding="utf-8")
            self.invoke(2, "init", "--sha256", DIGEST, script=script)


if __name__ == "__main__":
    unittest.main()
