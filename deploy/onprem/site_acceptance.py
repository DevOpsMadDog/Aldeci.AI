"""Validate a site's checklist attestation, not the archive, evidence or rollout.

Run init --sha256 HEX to create the blank document on stdout. Run
check PATH --sha256 HEX with the independently approved release tar digest.
Only the verified kit's checklist and the supplied local document are read.
"""

import json
import os
import re
import stat
import sys
from datetime import date
from pathlib import Path

CONTRACT = Path(__file__).resolve().with_name("site_checks.json")
SCHEMA = "aldeci.site-acceptance.v1"
TEXT = {"id", "check", "pass_when", "retain"}
BLANK = {"status": "pending", "owner": "", "evidence_ref": "", "date": ""}
LIMIT = 128 * 1024


def require(condition):
    if not condition:
        raise ValueError


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def read_json(path):
    def opener(name, flags):
        return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    with open(path, "rb", opener=opener) as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode))
        raw = stream.read(LIMIT + 1)
    require(len(raw) <= LIMIT)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)


def checklist(rows, keys):
    require(isinstance(rows, list) and len(rows) == 11)
    indexed = {}
    for row in rows:
        require(isinstance(row, dict) and row.keys() == keys)
        require(all(isinstance(value, str) for value in row.values()))
        require(all(row[key].strip() for key in TEXT))
        key = row["id"]
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", key))
        require(key not in indexed)
        indexed[key] = row
    return indexed


def evaluate(document, digest, contract):
    require(isinstance(document, dict))
    require(document.keys() == {"schema", "release_sha256", "checks"})
    require(document["schema"] == SCHEMA and document["release_sha256"] == digest)
    rows = checklist(document["checks"], TEXT | BLANK.keys())
    require(rows.keys() == contract.keys())
    counts = {"pending": 0, "fail": 0, "pass": 0}
    evidence = set()
    pending, failed = [], []
    today = date.today()
    for key, expected in contract.items():
        row = rows[key]
        require(all(row[field] == expected[field] for field in TEXT))
        status = row["status"]
        require(status in counts)
        counts[status] += 1
        owner, ref, day = row["owner"], row["evidence_ref"], row["date"]
        if status == "pending":
            pending.append(key)
        else:
            require(owner and ref and day)
            if status == "fail":
                failed.append(key)
        if owner:
            require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{1,47}", owner))
            require(
                owner.lower() not in {"unknown", "unassigned", "pending", "tbd", "none"}
            )
        if ref:
            # Local register IDs only. Never follow links or open evidence.
            require(re.fullmatch(r"EV-[0-9]{4,12}", ref) and ref not in evidence)
            evidence.add(ref)
        if day:
            require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day))
            require(date.fromisoformat(day) <= today)

    incomplete = bool(pending or failed)
    return int(incomplete), {
        "status": "incomplete" if incomplete else "attestation_complete",
        "counts": counts,
        "pending": pending,
        "failed": failed,
    }


def run(args):
    match args:
        case ["init", "--sha256", digest]:
            path = None
        case ["check", path, "--sha256", digest]:
            require(path and not path.startswith("-"))
        case _:
            raise ValueError
    require(re.fullmatch("[0-9a-f]{64}", digest))
    contract = checklist(read_json(CONTRACT), TEXT)
    if path is None:
        return 0, {
            "schema": SCHEMA,
            "release_sha256": digest,
            "checks": [{**row, **BLANK} for row in contract.values()],
        }
    return evaluate(read_json(path), digest, contract)


def main():
    try:
        code, result = run(sys.argv[1:])
        output = json.dumps(result, indent=2)
        require(len(output) < LIMIT)
    except (ValueError, OSError, RecursionError):
        # Never echo a filename, CLI value, evidence reference or parser error.
        code, output = 2, '{"status":"invalid"}'
    print(output)
    return code


if __name__ == "__main__":
    sys.exit(main())
