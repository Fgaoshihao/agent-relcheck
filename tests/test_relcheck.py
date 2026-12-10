"""Integration tests for the CLI, staged snapshots, and PDF demo."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1]


class RelcheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="relcheck test ")
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        for name in ("relcheck.py", "relcheck.json", ".gitignore"):
            shutil.copy2(SOURCE / name, self.repo)
        shutil.copytree(SOURCE / "demo", self.repo / "demo")
        self.git("init", "-q")
        self.git("config", "user.name", "Relcheck Test")
        self.git("config", "user.email", "relcheck@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")

    def run_command(self, command, status=0):
        result = subprocess.run(command, cwd=self.repo, capture_output=True, encoding="utf-8",
                                errors="replace")
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def git(self, *args, status=0):
        return self.run_command(["git", *args], status)

    def cli(self, *args, status=0):
        return self.run_command([sys.executable, "relcheck.py", *args], status)

    def checks(self, *args, status=0):
        result = json.loads(self.cli("check", "--json", *args, status=status))
        return {edge["id"]: edge for edge in result["results"]}

    def replace(self, path, old, new):
        target = self.repo / path
        text = target.read_text(encoding="utf-8")
        self.assertIn(old, text)
        target.write_text(text.replace(old, new), encoding="utf-8")

    def migrate_reader(self):
        self.replace("demo/pdf_api.py", "zero-based index", "one-based page number")
        self.replace("demo/pdf_api.py", "    pages = ", "    index -= 1\n    pages = ")
        self.replace("demo/preview.py", "page - 1", "page")

    def test_pdf_regression_is_blocked_from_staged_snapshot(self):
        self.assertEqual(set(self.checks("--all")), {"pdf-preview", "pdf-export"})
        self.cli("install-hook")
        self.cli("install-hook")
        self.migrate_reader()
        self.git("add", "demo/pdf_api.py", "demo/preview.py")
        # Leave the fix unstaged. Only the working-tree check should see it.
        self.replace("demo/export.py", "page - 1", "page")
        self.assertTrue(all(edge["status"] == "passed" for edge in self.checks().values()))
        results = self.checks("--staged", status=1)
        self.assertEqual(results["pdf-preview"]["status"], "passed")
        self.assertEqual(results["pdf-export"]["status"], "failed")
        self.assertEqual(results["pdf-export"]["expected"], {"2": "Contents"})
        self.assertEqual(results["pdf-export"]["actual"], {"2": "Cover"})
        rejected = self.git("commit", "-qm", "change page numbering", status=1)
        self.assertIn("[FAILED] pdf-export", rejected)
        self.git("add", "demo/export.py")
        self.git("commit", "-qm", "change page numbering and callers")
        self.replace("demo/export.py", "writer = PdfWriter()", "writer = PdfWriter()  # export")
        self.git("add", "demo/export.py")
        self.assertEqual(set(self.checks("--staged")), {"pdf-export"})

    def test_fragment_moved_without_changes_and_missing_end_marker(self):
        self.replace("demo/preview.py", "# relcheck:begin", "# unrelated\n\n# relcheck:begin")
        self.git("add", "demo/preview.py")
        self.assertEqual(self.checks("--staged"), {})
        self.replace("demo/preview.py", "# relcheck:end preview", "# end marker removed")
        self.git("add", "demo/preview.py")
        results = self.checks("--staged", status=2)
        self.assertEqual(set(results), {"pdf-preview"})
        self.assertIn("one ordered begin/end marker pair", results["pdf-preview"]["detail"])

    def test_create_and_checker_change(self):
        self.cli("create", "extra", "demo/pdf_api.py", "demo/preview.py#preview",
                 "--check", "demo/check_page.py", "--arg", "preview")
        self.cli("create", "extra", "demo/pdf_api.py", "demo/preview.py",
                 "--check", "demo/check_page.py", status=2)
        self.git("add", "relcheck.json")
        self.git("commit", "-qm", "register extra edge")
        self.replace("demo/check_page.py", '"Contents"', '"Updated contract"')
        self.git("add", "demo/check_page.py")
        results = self.checks("--staged", status=1)
        self.assertEqual(set(results), {"pdf-preview", "pdf-export", "extra"})


if __name__ == "__main__":
    unittest.main()
