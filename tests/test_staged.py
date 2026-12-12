"""All commits happen inside temporary repositories."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from evaluation.compare_selection import compare
from relcheck import create
from relcheck.staged import prepare
from relcheck.probe import verify


ROOT = Path(__file__).resolve().parents[1]
ZH = "zh-template-to-zh-title"


class StagedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "repo"
        shutil.copytree(ROOT, self.root, ignore=shutil.ignore_patterns(
            ".git", ".venv", "__pycache__", "*.egg-info", "build", "dist"))
        self.git("init", "-q")
        self.git("config", "user.name", "Relcheck Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", ".disabled-for-fixture")
        self.git("add", ".")

    def git(self, *args, success=True):
        p = subprocess.run(["git", *args], cwd=self.root, capture_output=True,
                           encoding="utf-8", timeout=120)
        self.assertEqual(p.returncode == 0, success, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def selection(self, directory="."):
        with tempfile.TemporaryDirectory() as tmp:
            return prepare(self.root / directory, Path(tmp))

    def stage(self, name, before, after):
        path = self.root / name
        text = path.read_text(encoding="utf-8")
        self.assertIn(before, text)
        path.write_text(text.replace(before, after, 1), encoding="utf-8")
        self.git("add", name)
        return text

    def test_trigger_and_scope(self):
        self.assertEqual(len(self.selection().edges), 3)
        self.git("commit", "-qm", "baseline")
        self.assertFalse(self.selection().edges)
        self.stage("demo/pyproject.toml", "[build-system]", "# package\n[build-system]")
        self.assertEqual(len(self.selection().edges), 2)
        self.git("restore", "--staged", ".")
        self.stage("relcheck/probe.py", "import os", "import os\n# shared")
        result = self.selection()
        self.assertEqual(len(result.edges), 3)
        self.assertTrue(any("共用验证器" in msg for msg in result.changes))
        self.git("restore", "--staged", ".")
        self.git("mv", "demo/src/reportgen/templates/zh.html", "renamed.html")
        result = self.selection()
        self.assertIn("renamed.html", result.unmapped)
        self.assertIn("zh.html", str(result.reasons[ZH]))

    def test_changed_expectation_and_deleted_manifest(self):
        self.git("commit", "-qm", "baseline")
        self.stage("relations.toml", "marker_count = 1", "marker_count = 0")
        result = self.selection()
        self.assertEqual([e.id for e in result.edges], [ZH])
        self.assertIn("marker_count", result.reviews[ZH])
        self.git("rm", "-f", "relations.toml")
        self.assertEqual(len(self.selection().reviews), 3)
        proc = subprocess.run([sys.executable, "-m", "relcheck", "verify", "--staged", "--json"],
                              cwd=self.root, capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["summary"]["review"], 3)

    def test_partial_nodes_and_script(self):
        self.git("commit", "-qm", "baseline")
        sub = "examples/pages"
        self.stage(f"{sub}/README.md", "顶部", "底部")
        self.stage(f"{sub}/pages.py", '"top"', '"bottom"')
        result = self.selection(sub)
        self.assertFalse(result.edges)
        self.assertEqual(len(result.skipped["page-number"]), 2)
        self.stage(f"{sub}/pages.py", "number - FIRST", "number")
        self.assertIn("read_page", str(self.selection(sub).reasons))
        self.git("restore", "--staged", ".")
        self.stage(f"{sub}/README.md", "页码约定", "编号说明")
        self.assertIn("#page-number", str(self.selection(sub).reasons))
        self.git("restore", "--staged", ".")
        self.stage(f"{sub}/checks/page_number.py", "import json", "# version 2\nimport json")
        self.assertEqual(len(self.selection(sub).edges), 1)

    def test_checkout_crlf_does_not_trigger_unchanged_fragments(self):
        self.git("config", "core.autocrlf", "true")
        self.git("add", "--renormalize", "examples/pages")
        self.git("commit", "-qm", "baseline")
        self.stage("examples/pages/pages.py", '"top"', '"bottom"')
        with tempfile.TemporaryDirectory() as tmp:
            result = prepare(self.root / "examples/pages", Path(tmp))
            self.assertIn(b"\r\n", (result.root / "pages.py").read_bytes())
            self.assertFalse(result.edges)
        self.stage("examples/pages/pages.py", "FIRST = 1", "FIRST = 0")
        self.assertIn("依赖改动 pages.py::const=FIRST", str(self.selection("examples/pages").reasons))

    def test_staged_constant_triggers_its_unchanged_reader(self):
        self.git("commit", "-qm", "baseline")
        path = "examples/pages/pages.py"
        original = self.stage(path, "FIRST = 1", "FIRST = 0")
        (self.root / path).write_text(original, encoding="utf-8")  # Only the index is broken.
        proc = subprocess.run(
            [sys.executable, "-m", "relcheck", "verify", "--staged", "--json"],
            cwd=self.root, encoding="utf-8", capture_output=True, timeout=30,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"})
        self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
        report = json.loads(proc.stdout)
        self.assertFalse(report["unmapped"])
        self.assertEqual([row["id"] for row in report["results"]], ["page-number"])
        row = report["results"][0]
        self.assertEqual(row["status"], "fail")
        self.assertIn("FIRST", str(row["reasons"]))
        self.assertIn("read_page", str(row["reasons"]))

    def test_consistent_contract_update_runs_once_and_passes(self):
        self.git("commit", "-qm", "baseline")
        self.stage("examples/pages/pages.py", "FIRST = 1", "FIRST = 0")
        self.stage("examples/pages/README.md", "`1`", "`0`")
        with tempfile.TemporaryDirectory() as tmp:
            result = prepare(self.root, Path(tmp))
            self.assertEqual([e.id for e in result.edges], ["page-number"])
            self.assertEqual(len(result.reasons["page-number"]), 2)
            row = verify(result.edges[0], result.root)
            self.assertEqual(row["status"], "pass")
            self.assertIn("read_page(0) 预期 A，实际 A", row["command"]["stdout"])

    def test_removed_dependency_and_ambiguous_definition(self):
        self.git("commit", "-qm", "baseline")
        filename = "examples/pages/pages.py"
        self.stage(filename, "FIRST = 1", "")
        self.assertIn("依赖移除", str(self.selection("examples/pages").reasons))
        self.git("restore", "--staged", "--worktree", filename)
        self.stage(filename, "FIRST = 1", "FIRST = 1\nFIRST = 0")
        with tempfile.TemporaryDirectory() as tmp:
            result = prepare(self.root / "examples/pages", Path(tmp))
            self.assertEqual(verify(result.edges[0], result.root)["status"], "review")

    def test_explicit_cross_file_constant(self):
        root = self.root / "examples/pages"
        settings = root / "settings.py"
        settings.write_text("FIRST = 1\nOTHER = 10\n", encoding="utf-8")
        self.stage("examples/pages/pages.py", "FIRST = 1", "from settings import FIRST")
        config = root / "relations.toml"
        config.unlink()
        args = ("README.md::md=#page-number", "pages.py::py=read_page", "checks/page_number.py")
        with self.assertRaisesRegex(ValueError, "找不到"):
            create(*args, watch=["settings.py::const=MISSING"], config=config)
        self.assertFalse(config.exists())
        create(*args, id="page-number", watch=["settings.py::const=FIRST"], config=config)
        self.git("add", ".")
        self.git("commit", "-qm", "watch one binding")
        self.stage("examples/pages/settings.py", "OTHER = 10", "OTHER = 99")
        self.assertFalse(self.selection("examples/pages").edges)
        self.stage("examples/pages/settings.py", "FIRST = 1", "FIRST = 0")
        with tempfile.TemporaryDirectory() as tmp:
            result = prepare(root, Path(tmp))
            self.assertFalse(result.unmapped)
            self.assertIn("显式监视", str(result.reasons))
            self.assertEqual(verify(result.edges[0], result.root)["status"], "fail")

    def test_hook_rejects_bad_index_then_allows_fix(self):
        self.git("commit", "-qm", "baseline")
        self.git("config", "core.hooksPath", ".githooks")
        name = "demo/src/reportgen/templates/zh.html"
        original = self.stage(name, "<title>周报</title>", "<title>错误</title>")
        (self.root / name).write_text(original, encoding="utf-8")  # Unstaged fix
        log = self.git("commit", "-m", "bad", success=False)
        self.assertIn("待复核", log)
        self.assertIn(ZH, log)
        self.stage(name, "本周进展", "新进展")
        log = self.git("commit", "-m", "fixed")
        self.assertIn(f"[通过] {ZH}", log)
        self.assertNotIn("en-template-to-en-title", log)


class ComparisonTests(unittest.TestCase):
    def test_selection_tradeoff(self):
        rows = compare()
        self.assertEqual(len(rows), 8)
        self.assertEqual(sum(row[2] == "skip" for row in rows), 3)
        self.assertEqual([r[0] for r in rows if r[1] != "pass" and r[2] == "skip"],
                         ["只改全局常量"])
        self.assertEqual(sum(row[3] == "skip" for row in rows), 1)
        self.assertEqual([r[0] for r in rows if r[4] == "skip"], ["无关小节", "无关函数"])
        for _, whole, _, mixed, inferred in rows:
            if whole != "pass":
                self.assertEqual(whole, mixed)
            if inferred == "skip":
                self.assertEqual(whole, "pass")
            else:
                self.assertEqual(whole, inferred)
