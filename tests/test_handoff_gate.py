"""Exercise the offline gate as a site process with synthetic receipts only."""

import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/onprem/handoff_gate.py"
HEADER = {
    "schema": "aldeci.handoff.v1",
    "scope": "tenant_open_findings",
    "status": "not_evaluated",
    "reason": "no_approved_policy",
}


def receipt(*, age=2, gaps=0, total=2):
    now = datetime.now(timezone.utc) - timedelta(seconds=age)
    counts = {"assigned_to": 1, "stale": 0, "invalid_date": 1}
    latest = {"assigned_to": gaps, "stale": 0, "invalid_date": gaps}
    return {
        **HEADER,
        "status": "blocked" if gaps else "ready",
        "reason": "metadata_gaps" if gaps else "all_records_complete",
        "policy": {
            "version": 2,
            "proposal_digest": "c" * 64,
            "required_fields": ["assigned_to"],
            "max_age_days": 30,
            "reviewed_at": (now - timedelta(days=1)).isoformat(),
        },
        "approved_snapshot": "a" * 64,
        "inputs_changed": True,
        "approval_baseline": {
            "as_of": (now - timedelta(days=2)).isoformat(),
            "total": 2,
            "complete": 1,
            "gaps": 1,
            "counts": counts,
        },
        "current": {
            "as_of": now.isoformat(),
            "snapshot": "b" * 64,
            "total": total,
            "complete": total - gaps,
            "gaps": gaps,
            "counts": latest,
        },
        "change": {
            "total": total - 2,
            "gaps": gaps - 1,
            "counts": {k: latest[k] - n for k, n in counts.items()},
        },
    }


class HandoffGateTest(unittest.TestCase):
    def check(self, data, code=3, reason="invalid_receipt", *args):
        result = subprocess.run(
            [sys.executable, "-I", "-S", str(SCRIPT), *args],
            input=data if isinstance(data, bytes) else json.dumps(data).encode(),
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, code, result.stderr)
        status = ("ready", "blocked", "not_evaluated", "invalid")[code]
        self.assertEqual(
            json.loads(result.stdout), {"status": status, "reason": reason}
        )
        if reason == "invalid_options":
            self.assertNotIn(b"private", result.stderr)
        else:
            self.assertEqual(result.stderr, b"")

    def test_approved_and_pinned(self):
        self.check(receipt(), 0, "all_records_complete", "--proposal-digest", "c" * 64)
        self.check(receipt(), 3, "proposal_mismatch", "--proposal-digest", "d" * 64)
        self.check(receipt(total=3), 0, "all_records_complete")

    def test_unchanged_blocked_with_overlapping_checks(self):
        r = receipt(gaps=1)
        r.update(approved_snapshot=r["current"]["snapshot"], inputs_changed=False)
        self.check(r, 1, "metadata_gaps")
        r.update(status="ready", reason="all_records_complete")
        self.check(r)

    def test_not_evaluated(self):
        self.check(HEADER, 2, "no_approved_policy")
        r = receipt(total=0)
        r.update(status="not_evaluated", reason="no_open_records")
        del r["change"]
        self.check(r, 2, "no_open_records")
        r.update(status="ready", reason="all_records_complete")
        self.check(r)
        r = receipt()
        del r["approval_baseline"], r["change"]
        self.check(r)
        r.update(status="not_evaluated", reason="approval_evidence_missing")
        self.check(r, 2, "approval_evidence_missing")

    def test_receipt_age_not_policy_age(self):
        self.check(receipt(age=301), 3, "stale_receipt")
        self.check(receipt(age=60), 3, "stale_receipt", "--max-age-seconds", "10")
        self.check(
            receipt(age=301), 0, "all_records_complete", "--max-age-seconds", "600"
        )
        self.check(receipt(age=-300), 3, "future_receipt")

    def test_inconsistent_receipts(self):
        for path, value in (
            ("schema", "aldeci.handoff.v2"),
            ("scope", "subset"),
            ("status", "blocked"),
            ("reason", "private"),
            ("policy.version", 0),
            ("policy.version", True),
            ("policy.proposal_digest", "invalid"),
            ("policy.max_age_days", 3651),
            ("policy.required_fields", ["assigned_to", "assigned_to"]),
            ("policy.required_fields", ["other"]),
            ("policy.reviewed_at", "2001-01-01T00:00:00Z"),
            ("current.as_of", "2026-01-01T00:00:00"),
            ("current.snapshot", "B" * 64),
            ("current.total", 2.0),
            ("current.complete", 1),
            ("current.gaps", False),
            ("current.counts.stale", 1),
            ("current.counts.asset_id", 0),
            ("approval_baseline.counts.stale", 1),
            ("approval_baseline.counts.assigned_to", -1),
            ("approval_baseline.counts.invalid_date", 2),
            ("change.total", False),
            ("change.gaps", 0),
            ("change.counts.invalid_date", 0),
            ("inputs_changed", 1),
            ("inputs_changed", False),
            ("approved_snapshot", "short"),
            ("examples", ["private"]),
        ):
            with self.subTest(path=path, value=value):
                r = receipt()
                obj = r
                *keys, last = path.split(".")
                for key in keys:
                    obj = obj[key]
                obj[last] = value
                self.check(r)
        r = receipt()
        r.update(approved_snapshot=r["current"]["snapshot"], inputs_changed=False)
        self.check(r)

    def test_bad_input(self):
        valid = json.dumps(receipt()).encode()
        for data in (
            b"",
            b"private",
            b"\xff",
            b"[]",
            b"null",
            valid + valid,
            valid + b" " * 16384,
            b'{"status":"private",' + valid[1:],
            valid.replace(b'"stale": 0', b'"stale": NaN'),
            b"[" * 4000,
        ):
            self.check(data)

    def test_bad_options_never_pass(self):
        for args in (
            ("--help",),
            ("--proposal-digest", "private"),
            ("--proposal-digest", "a" * 64, "--proposal-digest", "c" * 64),
            ("--max-age-seconds", "0"),
            ("--max-age-seconds", "86401"),
            ("--max-age-seconds", "private"),
        ):
            self.check(receipt(), 3, "invalid_options", *args)


if __name__ == "__main__":
    unittest.main()
