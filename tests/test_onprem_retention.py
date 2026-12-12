"""Capacity calculations require no customer data or mounted volumes."""

import importlib.util
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "deploy/onprem/retention.py"
SPEC = importlib.util.spec_from_file_location("retention", PATH)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class Retention(unittest.TestCase):
    def test_integer_bytes(self):
        self.assertEqual(module.retention_bytes(100, 7, 4, 12), 2500)
        self.assertEqual(module.retention_bytes(1, 0, 0, 0), 2)
        size = 2**54 + 1
        self.assertEqual(module.retention_bytes(size, 1, 0, 0), 3 * size)
        for args in ((0, 1, 1, 1), (True, 1, 1, 1), (1, -1, 0, 0), (1, 1.5, 0, 0)):
            with self.assertRaises((TypeError, ValueError)):
                module.retention_bytes(*args)

    def run_cli(self, args):
        output = io.StringIO()
        with redirect_stdout(output):
            code = module.main(args.split())
        return code, json.loads(output.getvalue())

    def test_capacity_boundary(self):
        args = "--archive-bytes 100 --daily 7 --weekly 4 --monthly 12 --budget-bytes "
        code, report = self.run_cli(args + "2500")
        self.assertEqual((code, report["status"]), (0, "within_budget"))
        self.assertEqual(report["working_bytes"], 200)
        self.assertEqual(report["retained_bytes"], 2300)
        code, report = self.run_cli(args + "2499")
        self.assertEqual(
            (code, report["status"], report["shortfall_bytes"]), (1, "shortfall", 1)
        )

    def test_invalid(self):
        args = "--archive-bytes 100 --daily 1 --weekly 0 --monthly 0 --budget-bytes 500"
        for invalid in (
            "",
            args.replace("daily 1", "daily 0"),
            args.replace("500", "-1"),
            args + " --daily 2",
            args.replace("100", "1.5"),
        ):
            self.assertEqual(self.run_cli(invalid), (2, {"status": "invalid"}))

    def test_input_limits(self):
        limit = 2**63 - 1
        fields = ("archive-bytes", "daily", "weekly", "monthly", "budget-bytes")
        args = " ".join(f"--{field} {limit}" for field in fields)
        code, report = self.run_cli(args)
        self.assertEqual(code, 1)
        self.assertEqual(report["required_bytes"], limit * (3 * limit + 2))
        for field in fields:
            with self.subTest(field=field):
                invalid = args.replace(f"--{field} {limit}", f"--{field} {limit + 1}")
                self.assertEqual(self.run_cli(invalid), (2, {"status": "invalid"}))

    def test_oversized_product_is_invalid_not_a_serialization_error(self):
        # Each operand fits Python's default 4300-digit limit, their product does not.
        large = "9" * 3000
        args = f"--archive-bytes {large} --daily {large} --weekly 0 --monthly 0 --budget-bytes 1"
        self.assertEqual(self.run_cli(args), (2, {"status": "invalid"}))


if __name__ == "__main__":
    unittest.main()
