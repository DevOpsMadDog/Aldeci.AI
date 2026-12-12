"""Check one ALDECI metadata handoff from trusted stdin, without network access."""

import argparse
import json
import re
import sys
from datetime import datetime, timezone

EXIT = {"ready": 0, "blocked": 1, "not_evaluated": 2, "invalid": 3}
LIMIT = 16384
DIGEST = re.compile("[0-9a-f]{64}")
FIELDS = {"assigned_to", "source_tool", "asset_id"}
HEADER = {"schema", "scope", "status", "reason"}
ACTIVE = HEADER | {"policy", "current", "approved_snapshot", "inputs_changed"}


def require(condition):
    if not condition:
        raise ValueError


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def shape(obj, keys):
    require(isinstance(obj, dict) and obj.keys() == keys)


def integer(n, minimum=0, maximum=2**63 - 1):
    require(type(n) is int and minimum <= n <= maximum)


def timestamp(value):
    pattern = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)"
    require(re.fullmatch(pattern, value, re.ASCII))
    return datetime.fromisoformat(value)


def report_time(report, checks, *, current=False):
    keys = {"as_of", "total", "complete", "gaps", "counts"}
    if current:
        keys.add("snapshot")
    shape(report, keys)
    integer(report["total"], 0 if current else 1)
    integer(report["complete"])
    gaps, counts = report["gaps"], report["counts"]
    integer(gaps)
    require(report["complete"] + gaps == report["total"])
    shape(counts, checks)
    for n in counts.values():
        integer(n, 0, gaps)
    # A record may fail multiple checks, but at most one last-seen check.
    require(counts["stale"] + counts["invalid_date"] <= gaps <= sum(counts.values()))
    return timestamp(report["as_of"])


def validate_change(change, current, baseline, checks):
    shape(change, {"total", "gaps", "counts"})
    shape(change["counts"], checks)
    for key in ("total", "gaps"):
        delta = change[key]
        require(type(delta) is int and delta == current[key] - baseline[key])
    for key, delta in change["counts"].items():
        require(
            type(delta) is int
            and delta == current["counts"][key] - baseline["counts"][key]
        )


def evaluate(receipt, max_age, pin):
    require(receipt["schema"] == "aldeci.handoff.v1")
    require(receipt["scope"] == "tenant_open_findings")
    decision = receipt["status"], receipt["reason"]
    if decision == ("not_evaluated", "no_approved_policy"):
        shape(receipt, HEADER)
        return decision

    policy, current = receipt["policy"], receipt["current"]
    shape(
        policy,
        {
            "version",
            "proposal_digest",
            "reviewed_at",
            "required_fields",
            "max_age_days",
        },
    )
    integer(policy["version"], 1)
    integer(policy["max_age_days"], 1, 3650)
    require(DIGEST.fullmatch(policy["proposal_digest"]))
    fields = policy["required_fields"]
    require(isinstance(fields, list) and 1 <= len(fields) <= len(FIELDS))
    require(len(set(fields)) == len(fields) and set(fields) <= FIELDS)
    checks = set(fields) | {"stale", "invalid_date"}
    as_of = report_time(current, checks, current=True)
    reviewed = timestamp(policy["reviewed_at"])
    require(reviewed <= as_of)
    require(DIGEST.fullmatch(receipt["approved_snapshot"]))
    require(DIGEST.fullmatch(current["snapshot"]))
    changed = current["snapshot"] != receipt["approved_snapshot"]
    require(receipt["inputs_changed"] is changed)

    if decision == ("not_evaluated", "approval_evidence_missing"):
        shape(receipt, ACTIVE)
    else:
        baseline = receipt["approval_baseline"]
        require(report_time(baseline, checks) <= reviewed)
        if not changed:
            for key in ("total", "gaps", "counts"):
                require(baseline[key] == current[key])
        approved = ACTIVE | {"approval_baseline"}
        if not current["total"]:
            shape(receipt, approved)
            require(decision == ("not_evaluated", "no_open_records"))
        else:
            shape(receipt, approved | {"change"})
            validate_change(receipt["change"], current, baseline, checks)
            if current["gaps"]:
                require(decision == ("blocked", "metadata_gaps"))
            else:
                require(decision == ("ready", "all_records_complete"))

    age = (datetime.now(timezone.utc) - as_of).total_seconds()
    if age < 0:
        return "invalid", "future_receipt"
    if age > max_age:
        return "invalid", "stale_receipt"
    if pin is not None and pin != policy["proposal_digest"]:
        return "invalid", "proposal_mismatch"
    return decision


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # No option values in logs; reserve exit zero exclusively for readiness.
        raise ValueError


def run():
    parser = Parser(description=__doc__, allow_abbrev=False, add_help=False)
    parser.add_argument(
        "--max-age-seconds", action="append", type=int, help="1 to 86400 (default 300)"
    )
    parser.add_argument(
        "--proposal-digest",
        action="append",
        help="approved proposal SHA-256 (lowercase hex)",
    )
    try:
        args = parser.parse_args()
        (max_age,) = args.max_age_seconds or [300]
        (pin,) = args.proposal_digest or [None]
        integer(max_age, 1, 86400)
        require(pin is None or DIGEST.fullmatch(pin))
    except ValueError:
        parser.print_help(sys.stderr)
        return "invalid", "invalid_options"

    try:
        raw = sys.stdin.buffer.read(LIMIT + 1)
        require(len(raw) <= LIMIT)
        receipt = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
        return evaluate(receipt, max_age, pin)
    except (KeyError, TypeError, ValueError, RecursionError, OSError):
        return "invalid", "invalid_receipt"


if __name__ == "__main__":
    status, reason = run()
    print(json.dumps({"status": status, "reason": reason}, separators=(",", ":")))
    sys.exit(EXIT[status])
