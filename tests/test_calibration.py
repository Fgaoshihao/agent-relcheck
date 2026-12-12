import contextlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from relcheck.__main__ import main


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/pages"


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "pages"
        shutil.copytree(EXAMPLE, self.root)
        self.code = self.root / "pages.py"
        self.check = self.root / "checks/page_number.py"

    def run_cases(self, expected):
        before = self.code.read_bytes()
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = main(["calibrate", "--config", str(self.root / "relations.toml"),
                         "--edge", "page-number", "--json"])
        self.assertEqual(code, expected, stream.getvalue())
        self.assertEqual(before, self.code.read_bytes())
        return json.loads(stream.getvalue())

    def test_known_defects(self):
        row = self.run_cases(0)["results"][0]
        self.assertEqual(row["dependencies"][0]["path"], ["read_page", "FIRST"])
        report = row["calibration"]
        self.assertEqual(report["caught"], 3)
        self.assertEqual(report["total"], 3)
        self.assertTrue(all(c["command"]["returncode"] == 1 for c in report["cases"]))

    def test_only_checking_first_page_misses_two_errors(self):
        text = self.check.read_text(encoding="utf-8")
        self.check.write_text(text.replace('("A", "B", "C")', '("A",)'), encoding="utf-8")
        report = self.run_cases(1)["results"][0]["calibration"]
        self.assertEqual(report["baseline"], "pass")
        self.assertEqual(report["caught"], 1)
        self.assertEqual([c["id"] for c in report["cases"] if c["outcome"] == "missed"],
                         ["always-first", "wrap-at-two"])

    def test_crash_and_invalid_replacement_get_no_credit(self):
        cases = self.root / "faults.toml"
        text = cases.read_text(encoding="utf-8")
        cases.write_text(text.replace('after = "FIRST = 0"', 'after = "FIRST = 1/0"')
                         .replace('before = "pages[number - FIRST]"', 'before = "absent"', 1),
                         encoding="utf-8")
        report = self.run_cases(2)["results"][0]["calibration"]
        self.assertEqual(report["caught"], 1)
        self.assertEqual([c["outcome"] for c in report["cases"]], ["invalid", "invalid", "caught"])

    def test_failing_baseline_stops_before_mutations(self):
        self.check.write_text("raise SystemExit(1)", encoding="utf-8")
        report = self.run_cases(1)["results"][0]["calibration"]
        self.assertEqual(report["baseline"], "fail")
        self.assertFalse(report["cases"])

    def test_fault_cannot_modify_the_check_or_escape_project(self):
        path = self.root / "faults.toml"
        cases = path.read_text(encoding="utf-8")
        for name in ("../outside.py", "C:/outside.py", "./C:outside.py", "checks/page_number.py"):
            path.write_text(cases.replace('"pages.py"', f'"{name}"'), encoding="utf-8")
            self.assertIn("error", self.run_cases(2))
