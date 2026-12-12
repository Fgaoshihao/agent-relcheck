import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from evaluation.compare_budget import replay
from relcheck.__main__ import main
from relcheck.config import parse_config
from relcheck.planner import propose


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/pages"


class PlannerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "pages"
        shutil.copytree(EXAMPLE, self.root)
        self.config = self.root / "relations.toml"
        self.edges = parse_config(self.config.read_text(encoding="utf-8"))

    def plan(self, tokens=900, seconds=60, **kw):
        return propose(self.edges, self.root, tokens=tokens, seconds=seconds, **kw)

    def test_budget_and_priority(self):
        hints = [("b", "medium"), ("a", "low"), ("a", "high"), ("cosmetic", "low")]
        for tokens, seconds, expected in [
            (0, 60, []), (900, 19, []), (300, 20, ["basic"]),
            (899, 60, ["basic", "basic"]), (900, 60, ["calibrated"]),
            (99999, 99999, ["calibrated", "basic"]),
        ]:
            plan = self.plan(tokens, seconds, candidates=hints)
            picks = [d for d in plan["decisions"] if d["action"] != "defer"]
            self.assertEqual(len(plan["decisions"]), 3)
            self.assertEqual([d["action"] for d in picks], expected)
            self.assertEqual([d["id"] for d in picks], ["a", "b"][:len(expected)])
            self.assertLessEqual(plan["estimated"]["tokens"], tokens)
            self.assertLessEqual(plan["estimated"]["seconds"], seconds)

    def test_caps_and_reuse(self):
        hints = [("new", "high"), ("page-number", "high"), ("another", "medium")]
        result = self.plan(3000, 500, candidates=hints, max_edges=1)
        self.assertEqual(result["additions"], 0)
        self.assertEqual(result["decisions"][0]["action"], "reuse")
        self.assertEqual(self.plan(3000, 500, candidates=hints, limit=1)["additions"], 1)
        self.assertEqual(self.plan(3000, 500, candidates=hints, limit=0)["additions"], 0)
        self.assertFalse(self.plan()["decisions"])

    def test_automatic_dependencies_and_additional_watch(self):
        deps = [("page-number", "pages.py::const=FIRST"), ("page-number", "pages.py::py=toolbar")]
        plan = self.plan(80, 5, dependencies_to_add=deps * 2, max_edges=1)
        self.assertEqual([x["action"] for x in plan["decisions"]], ["reuse", "watch"])
        self.assertEqual(plan["estimated"], {"tokens": 80, "seconds": 5})
        self.assertEqual(plan["additions"], 0)
        with self.assertRaises(ValueError):
            self.plan(dependencies_to_add=[("page-number", "../bad.py")])

    def test_maintenance_and_recent_medians(self):
        history = self.root / "costs.jsonl"
        samples = [dict(action="maintain", tokens=100, seconds=4)]
        samples += [dict(action="basic", tokens=100, seconds=8)] * 9
        samples += [dict(action="basic", tokens=9999, seconds=400)]
        history.write_text("".join(json.dumps(x) + "\n" for x in samples), encoding="utf-8")
        opts = dict(history=history, candidates=[("new", "high")])
        self.assertEqual(self.plan(199, 12, **opts)["additions"], 0)
        plan = self.plan(200, 12, **opts)
        self.assertEqual(plan["reserved"], {"tokens": 100, "seconds": 4})
        self.assertEqual(plan["estimated"], {"tokens": 100, "seconds": 8})
        self.assertEqual(plan["prices"]["basic"]["tokens_samples"], 9)
        self.assertEqual(plan["prices"]["calibrated"]["tokens_samples"], 0)
        self.assertEqual(self.plan(50, 1, **opts)["additions"], 0)

    def test_implicit_history_changes_plan_without_rewriting_any_files(self):
        argv = ["plan", "--config", str(self.config), "--tokens", "900", "--seconds", "60",
                "--candidate", "export", "high", "--json"]

        def action():
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(argv), 0)
            return json.loads(out.getvalue())["decisions"][0]["action"]

        before = self.config.read_bytes()
        self.assertEqual(action(), "calibrated")
        history = self.root / "relcheck-costs.jsonl"
        history.write_text('{"action": "maintain", "seconds": 25}')
        self.assertEqual(action(), "basic")
        history.write_text('{"action": "maintain", "tokens": 810}')
        self.assertEqual(action(), "defer")
        self.assertEqual(before, self.config.read_bytes())

    def test_prior_runtime_reserves_only_due_verification_once(self):
        report = self.root / "prior.json"
        report.write_text(json.dumps({"mode": "worktree", "results": [
            {"id": "page-number", "status": "pass", "elapsed_ms": 5500},
            {"id": "old", "status": "pass", "elapsed_ms": 70000}]}))
        history = self.root / "costs.jsonl"
        history.write_text('{"action":"maintain","seconds":2}')
        options = dict(candidates=[("new", "medium")], report=report, history=history)
        plan = self.plan(500, 25, **options)
        self.assertEqual(plan["reserved"]["seconds"], 6)
        self.assertEqual(plan["additions"], 0)
        self.assertEqual(self.plan(500, 25, required=[], **options)["additions"], 1)

    def test_failures_are_not_missed_bugs(self):
        report = self.root / "failure.json"
        report.write_text(json.dumps({"results": [{"id": "page-number", "status": "fail"}]}))
        plan = self.plan(report=report)
        self.assertEqual(plan["decisions"][0]["action"], "review")
        self.assertEqual(plan["estimated"]["tokens"], 0)

    def test_staged_plan_never_suppresses_required_checks(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        # Git can normalize CRLF when staging. Compare the index to itself.
        original = subprocess.check_output(["git", "show", ":relations.toml"], cwd=self.root)
        self.config.write_text("edges=[]")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["plan", "--config", str(self.config), "--staged",
                                   "--tokens", "0", "--seconds", "0", "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["required"], ["page-number"])
        self.assertEqual(self.config.read_text(), "edges=[]")
        self.assertEqual(subprocess.check_output(["git", "show", ":relations.toml"], cwd=self.root),
                         original)

    def test_weak_check_feedback(self):
        self.assertEqual(list(replay()), [(100, 10, "defer", None), (350, 25, "basic", 1),
                                         (600, 40, "strengthen", 3), (950, 65, "calibrated", 3)])

    def test_invalid_budget_risk_and_history(self):
        with self.assertRaises(ValueError):
            self.plan(-1)
        with self.assertRaises(ValueError):
            self.plan(candidates=[("new", "super")])
        path = self.root / "invalid.jsonl"
        for text in ('{"action":"watch","seconds":-1}', '{"action":"unknown"}', 'not JSON'):
            path.write_text(text, encoding="utf-8")
            with self.assertRaises(ValueError):
                self.plan(history=path)
