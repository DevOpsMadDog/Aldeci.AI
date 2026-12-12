"""Estimate backup storage using a site-supplied upper bound per full archive.

Each input must be an integer from 0 through 9223372036854775807. Archive
size and the total retained copy count must be positive. Invalid inputs
print {"status":"invalid"} and exit 2.
"""

import argparse
import json
import sys

MAX_INPUT = 2**63 - 1


def retention_bytes(archive_bytes, daily, weekly, monthly):
    for value in (archive_bytes, daily, weekly, monthly):
        if type(value) is not int:
            raise TypeError
        if not 0 <= value <= MAX_INPUT:
            raise ValueError
    if not archive_bytes:
        raise ValueError
    # One new backup and one private restore staging copy. No deduplication.
    return archive_bytes * (daily + weekly + monthly + 2)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError


def main(argv):
    parser = Parser(description=__doc__, allow_abbrev=False)
    for field in ("archive-bytes", "daily", "weekly", "monthly", "budget-bytes"):
        parser.add_argument("--" + field, action="append", required=True, type=int)
    try:
        args = parser.parse_args(argv)
        if any(len(values) != 1 for values in vars(args).values()):
            raise ValueError
        (budget,) = args.budget_bytes
        (archive,) = args.archive_bytes
        copies = (args.daily[0], args.weekly[0], args.monthly[0])
        required = retention_bytes(archive, *copies)
        if not 0 <= budget <= MAX_INPUT or sum(copies) == 0:
            raise ValueError
        result = {
            "status": "within_budget" if budget >= required else "shortfall",
            "retained_copies": sum(copies),
            "retained_bytes": required - 2 * archive,
            "working_bytes": 2 * archive,
            "required_bytes": required,
            "shortfall_bytes": max(0, required - budget),
        }
        output = json.dumps(result, sort_keys=True)
    except (TypeError, ValueError):
        print('{"status":"invalid"}')
        return 2
    print(output)
    return int(budget < required)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
