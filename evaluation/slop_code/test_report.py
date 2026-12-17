"""Offline fixtures for SlopCodeBench reports. No solver or hidden tests required."""
import json
import tempfile
import unittest
from pathlib import Path

from evaluation.slop_code.compare_runs import SHARED, _commands, compare
from evaluation.slop_code.report import adoption, write_report


def lines(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def event(action, **fields):
    return dict(action=action, elapsed_ms=1.2, exit_code=0, **fields)


def counts(n, bad):
    return dict(total=n, failed=bad, passed=n - bad)


def checkpoint(root, arm, step, *, failure=False):
    folder = root / arm / str(step)
    folder.mkdir(parents=True)
    turn = lambda n: dict(type="turn.completed", usage=dict(
        input_tokens=n, cached_input_tokens=n // 2, output_tokens=30))
    lines(folder / "agent.jsonl", [
        dict(type="thread.started", thread_id=f"private-{step}"), turn(90),
        dict(type="item.started", item=dict(type="command_execution", id=1, command="echo private")),
        dict(type="item.completed", item=dict(type="command_execution", id=1, exit_code=1)),
        turn(100),
    ])
    (folder / "run.json").write_text(json.dumps(dict(exit_code=0, elapsed_seconds=30.5,
                                                    model_calls=5, reasoning_output_tokens=8)))
    cases = [f"private-test-{i}" for i in range(step)]
    (folder / "grade.json").write_text(json.dumps(dict(
        status="graded", checkpoint=step, strict=not failure, iso=True, core=True,
        current_core=counts(1, 0), current=counts(1, 0), total=counts(step, int(failure)),
        regression=counts(step - 1, int(failure)), duration_seconds=3,
        case_ids=dict(passed=cases[int(failure):], failed=cases[:int(failure)]))))
    return folder


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_command_mentions_count_quoted_cli_paths_but_not_commands_still_running(self):
        command = ('"$HOME/.relcheck-tool/bin/relcheck" list --outline && '
                   "'/some dir/bin/relcheck' check --review graph:e1")
        item = dict(type="command_execution", command=command)
        lines(self.root / "agent.jsonl", [
            dict(type="item.started", item=item),
            dict(type="item.completed", item=item),
            dict(type="item.completed", item=dict(item, command="relcheck check --review")),
        ])
        self.assertEqual(_commands(self.root), {"list_outline": 1, "check_review": 2})

    def test_treatment_against_historical_pair_checks_inputs_and_keeps_arms_separate(self):
        previous, rerun = self.root / "previous", self.root / "rerun"
        shared = dict.fromkeys(SHARED, "same")
        shared.update(problem="file_backup", checkpoints=4)
        for root, arms in ((previous, ["relcheck", "baseline"]), (rerun, ["relcheck"])):
            root.mkdir()
            (root / "manifest.json").write_text(json.dumps(dict(shared, order=arms)))
            for arm in arms:
                for n in range(1, 5):
                    checkpoint(root, arm, n, failure=root == previous and arm == "relcheck" and n == 4)
        result = compare(previous, rerun)
        controls = result["historical_controls"]
        self.assertEqual(controls["baseline"]["rerun_minus_control"]["strict"], 0)
        older = controls["previous_relcheck"]
        self.assertEqual(older["rerun_minus_control"]["strict"], 1)
        self.assertEqual(older["paired_cases"][-1]["all"]["relcheck_only"], 1)
        self.assertIsNone(older["rerun_minus_control"]["estimated_usd"])
        self.assertNotIn("private", json.dumps(result))
        self.assertFalse((rerun / "baseline").exists())
        path = rerun / "relcheck/4/grade.json"
        grade = json.loads(path.read_text())
        grade["case_ids"]["passed"][0] = "other"
        path.write_text(json.dumps(grade))
        with self.assertRaisesRegex(ValueError, "case identities"):
            compare(previous, rerun)
        shared.update(model="different", order=["relcheck"])
        (rerun / "manifest.json").write_text(json.dumps(shared))
        with self.assertRaisesRegex(ValueError, "trial conditions"):
            compare(previous, rerun)

    def test_adoption_requires_observed_results_or_successful_mutation(self):
        folders = [checkpoint(self.root, "relcheck", k) for k in range(1, 5)]
        self.assertEqual(adoption(self.root), "unknown")
        for folder in folders:
            (folder / "events.jsonl").touch()
        self.assertEqual(adoption(self.root), "unused")
        path = folders[1] / "events.jsonl"
        lines(path, [event("list"), event("init"), event("check", results=[]),
                     {**event("create"), "exit_code": 1}])
        self.assertEqual(adoption(self.root), "setup_only")
        write_report(self.root)
        text = (self.root / "report.md").read_text()
        self.assertIn("查询列表 1 次", text)
        self.assertIn("1 次以非零状态退出", text)
        lines(path, [event("verify", results=[dict(status="pass", id="private")])])
        self.assertEqual(adoption(self.root), "used")
        lines(path, [event("private")])
        self.assertEqual(adoption(self.root), "unknown")
        self.assertNotIn("private", json.dumps(write_report(self.root)))

    def test_pair_counts_last_usage_and_unbroken_history(self):
        for step in range(1, 5):
            path = checkpoint(self.root, "relcheck", step, failure=step in (2, 3))
            rows = [event("create", id="graph:private")] if step == 1 else []
            rows.append(event("check", results=[dict(id="graph:private", status="pass",
                                                     section_changed=True, judge_cache="hit")]))
            lines(path / "events.jsonl", rows)
        report = write_report(self.root)
        self.assertEqual(report["problem"], "file_backup")
        self.assertIsNone(report["relcheck_minus_baseline"])
        self.assertEqual(report["adoption"], "used")
        data = report["arms"]["relcheck"]
        total = data["totals"]
        self.assertEqual(total["total_tokens"], 520)
        self.assertEqual(total["uncached_input_tokens"], 200)
        self.assertEqual(total["reasoning_output_tokens"], 32)
        self.assertEqual(total["turns"], 8)
        self.assertEqual(total["model_calls"], 20)
        self.assertEqual(total["tool_calls"], 4)
        self.assertEqual(total["tool_failures"], 4)
        self.assertIsNone(total["estimated_usd"])
        self.assertEqual(total["unique_prior_pass_now_failed"], 1)
        self.assertEqual(total["regression_failed"], 2)
        self.assertEqual([r["previous_pass_now_failed"] for r in data["checkpoints"]], [None, 1, 0, 0])
        self.assertEqual([r["previous_fail_now_passed"] for r in data["checkpoints"]], [None, 0, 0, 1])
        stats = data["observed_relcheck"]
        self.assertEqual(stats["successful_mutations"]["create"], 1)
        self.assertEqual(stats["graph_usage"]["phases"]["incremental_after_pass"], 3)
        self.assertEqual(stats["cross_checkpoint_checked_edges"], 3)
        self.assertEqual(stats["judge_cache"]["hit"], 4)
        for step in range(1, 5):
            checkpoint(self.root, "baseline", step)
        delta = write_report(self.root)["relcheck_minus_baseline"]
        self.assertEqual(delta["strict"], -2)
        self.assertEqual(delta["iso"], 0)
        self.assertIsNone(delta["estimated_usd"])
        for ext in ("md", "json"):
            self.assertNotIn("private", (self.root / f"report.{ext}").read_text())

    def test_database_fifth_checkpoint_controls_completion_and_counts(self):
        (self.root / "manifest.json").write_text('{"problem":"database_migration"}')
        for step in range(1, 5):
            path = checkpoint(self.root, "relcheck", step, failure=step == 3)
            (path / "events.jsonl").touch()
        self.assertEqual(adoption(self.root), "unknown")
        self.assertIsNone(write_report(self.root)["arms"]["relcheck"]["totals"])
        path = checkpoint(self.root, "relcheck", 5, failure=True)
        lines(path / "events.jsonl", [event("create", id="graph:private")])
        self.assertEqual(adoption(self.root), "used")
        for step in range(1, 6):
            checkpoint(self.root, "baseline", step)
        report = write_report(self.root)
        self.assertEqual(report["problem"], "database_migration")
        data = report["arms"]["relcheck"]
        self.assertEqual(data["graded"], 5)
        self.assertEqual(data["totals"]["total_tokens"], 650)
        self.assertEqual(data["totals"]["unique_prior_pass_now_failed"], 1)
        self.assertEqual(data["observed_relcheck"]["successful_mutations"]["create"], 1)
        self.assertEqual(data["checkpoints"][4]["previous_pass_now_failed"], 1)
        delta = report["relcheck_minus_baseline"]
        self.assertEqual(delta["previous_pass_now_failed"], 2)
        self.assertEqual(delta["previous_fail_now_passed"], 1)
        text = (self.root / "report.md").read_text()
        self.assertIn("SlopCodeBench · database_migration", text)
        self.assertIn("5 关合计", text)
        self.assertNotIn("private", text)

    def test_transitions_require_adjacent_evidence(self):
        for step in range(1, 5):
            checkpoint(self.root, "relcheck", step, failure=step == 3)
        path = self.root / "relcheck/2/grade.json"
        grade = json.loads(path.read_text())
        grade.pop("case_ids")
        path.write_text(json.dumps(grade))
        arm = write_report(self.root)["arms"]["relcheck"]
        self.assertIsNone(arm["totals"]["previous_pass_now_failed"])
        self.assertIsNone(arm["totals"]["previous_fail_now_passed"])
        self.assertIsNone(arm["totals"]["unique_prior_pass_now_failed"])
        self.assertEqual([r["previous_fail_now_passed"] for r in arm["checkpoints"]], [None, None, None, 1])
        grade["case_ids"] = dict(passed=["unknown1", "unknown2"], failed=[])
        path.write_text(json.dumps(grade))
        arm = write_report(self.root)["arms"]["relcheck"]
        self.assertEqual([r["previous_pass_now_failed"] for r in arm["checkpoints"]], [None, None, None, 0])

    def test_unknown_manifest_does_not_silently_use_four_steps(self):
        (self.root / "manifest.json").write_text('{"problem":"private"}')
        with self.assertRaises(ValueError):
            write_report(self.root)

    def test_pair_retains_only_comparable_previous_successes(self):
        for arm in ("baseline", "relcheck"):
            for n in range(1, 5):
                checkpoint(self.root, arm, n, failure=(n == 2 and arm == "baseline"))
        pair = write_report(self.root)["paired_cases"]
        self.assertEqual(pair[1]["retained_from_both"], dict(total=1, relcheck_only=1,
                                                           baseline_only=0, both=0, neither=0))
        self.assertEqual(pair[2]["retained_from_both"]["total"], 1)
        self.assertEqual(pair[2]["current"]["both"], 1)
        path = self.root / "baseline/2/grade.json"
        grade = json.loads(path.read_text())
        grade["case_ids"]["failed"] = ["unmatched"]
        path.write_text(json.dumps(grade))
        self.assertIsNone(write_report(self.root)["paired_cases"])

    def test_malformed_missing_or_interrupted(self):
        path = checkpoint(self.root, "relcheck", 1)
        (path / "grade.json").write_text('{"status": "infra_invalid", "error": "private"}')
        path = checkpoint(self.root, "relcheck", 2)
        (path / "run.json").write_text('{"exit_code": 2}')
        path = checkpoint(self.root, "relcheck", 3)
        (path / "agent.jsonl").write_text("{incomplete")
        report = write_report(self.root)
        self.assertNotIn("private", json.dumps(report))
        arm = report["arms"]["relcheck"]
        self.assertIsNone(arm["totals"])
        self.assertIsNone(report["relcheck_minus_baseline"])
        self.assertEqual([r["status"] for r in arm["checkpoints"]],
                         ["infra_invalid", "agent_failed", "graded", "pending"])
        self.assertFalse(arm["checkpoints"][2]["usage"]["complete"])
