"""No live agent, credentials, downloads, or daemon required."""
import json
import sys
from types import SimpleNamespace

import pytest

from evaluation.swe_milestone import adapter, pilot


def test_preflight_without_docker(tmp_path, monkeypatch):
    (tmp_path / "manifests").mkdir()
    manifest = tmp_path / "manifests" / f"digests-{adapter.VERSION}.tsv"
    manifest.write_text("".join(
        f"swe-milestone/{adapter.REPO}__{name}:{adapter.VERSION}\timage@sha256:example\n"
        for name in ["base-offline", "one"]))
    monkeypatch.setattr(pilot.shutil, "which", lambda _: None)
    assert pilot.docker_preflight(tmp_path, ["one"]) == {
        "ready": False, "reason": "docker_not_installed", "required": 2}


def test_observed_calls_are_separate_from_requests(tmp_path):
    path = tmp_path / "calls"
    assert pilot.tool_stats(path) is None
    path.write_text(json.dumps({"action": "verify", "elapsed_ms": 3, "exit_code": 1,
                                "results": [{"status": "fail", "judge_cache": "hit"}]}) + "\n")
    result = pilot.tool_stats(path)
    assert result["checks"] == {"fail": 1}
    assert result["judge_cache"] == {"hit": 1}
    assert result["nonzero_exits"] == 1


def test_missing_or_invalid_milestones_block_comparison(tmp_path, monkeypatch):
    rows = {}
    def summary(*args):
        return {"evaluated": len(rows), "score_reliable": 50.0, "resolved": 1}

    official = SimpleNamespace(
        load_e2e_results=lambda *a: (rows, {}),
        is_infra_invalid=lambda row: row.get("infra_invalid", False),
        is_resolved=lambda row: row.get("resolved", False),
        calculate_score_reliable=lambda row: int(row.get("resolved", False)),
        compute_repo_summary=summary)
    monkeypatch.setitem(sys.modules, "harness.e2e", SimpleNamespace(collect_results=official))
    ids = ["one", "two"]
    assert pilot.collect(tmp_path, "x", ids)["status"] == "not_run"
    for name in pilot.ARMS:
        trial = tmp_path / "e2e_trial" / name
        trial.mkdir(parents=True)
        (trial / "relcheck-profile.json").write_text(json.dumps({
            "arm": name, "model": "fixture", "tool_sha256": name if name == "relcheck" else None}))
    def report():
        return {name: pilot.collect(tmp_path, name, ids) for name in pilot.ARMS}

    rows["one"] = {"resolved": True}
    assert report()["baseline"]["status"] == "incomplete"
    assert pilot.compare(report()) is None
    rows["two"] = {"infra_invalid": True}
    assert report()["baseline"]["status"] == "infra_invalid"
    assert pilot.compare(report()) is None
    rows["two"] = {"eval_status": "failed", "dag_status": "unlocked", "error": "Docker runtime missing"}
    assert report()["baseline"]["status"] == "infra_invalid"
    assert report()["baseline"]["milestones"]["two"]["score"] is None
    rows["two"] = {"resolved": False}
    arms = report()
    assert pilot.compare(arms) == {"resolved": 0, "score_points": 0.0}
    assert arms["baseline"]["usage"]["total_tokens"] is None
    arms["relcheck"]["profile"]["model"] = "different"
    assert pilot.compare(arms) is None
    arms = report()
    arms["relcheck"]["runtime"]["agent_version"] = "another-build"
    assert pilot.compare(arms) is None


@pytest.mark.parametrize("first,second", [("baseline", "relcheck"), ("relcheck", "baseline")])
def test_pair_stops_after_unscored_first_arm_and_preserves_report(tmp_path, monkeypatch, first, second):
    from evaluation.swe_milestone import __main__ as paired

    monkeypatch.setenv("UNIFIED_API_KEY", "mock")
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(pilot, "inspect_task", lambda *args: {"classifications": {"one": {}}})
    monkeypatch.setattr(pilot, "docker_preflight", lambda *args: {"ready": True})
    calls = []
    def run(argv, **kwargs):
        calls.append((argv[argv.index("--arm") + 1], "--plan" in argv))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(paired.subprocess, "run", run)
    monkeypatch.setattr(pilot, "collect", lambda *args: {"status": "infra_invalid", "score": None})
    output = tmp_path / "status.json"
    code = paired.main(["run", "--harness", str(tmp_path), "--data-root", str(tmp_path),
                        "--model", "fixture", "--output", str(output), "--first-arm", first])
    assert code == 1
    assert calls == [("baseline", True), ("relcheck", True), (first, False)]
    result = json.loads(output.read_text())
    assert result["planned_order"] == [first, second]
    assert result["arms"][first]["status"] == "infra_invalid"
    assert second not in result["arms"]
    assert "mock" not in output.read_text()


def test_retry_only_skips_closed_initialization_with_no_activity(tmp_path):
    trial = tmp_path / "e2e_trial/nav_baseline_001"
    (trial / "log").mkdir(parents=True)
    (trial / "trial_metadata.json").write_text("{}")
    (trial / "relcheck-profile.json").write_text('{"arm":"baseline"}')
    (trial / "orchestrator.log").write_text("Setting up E2E environment...\nCleanup complete.\n")
    stats = trial / "agent_stats.json"
    zero = {"total_turns": 0, "total_tool_calls": 0, "session_count": 0}
    stats.write_text(json.dumps({"summary": zero}))

    def select(retry=True):
        return pilot.trial_name(tmp_path, "nav", "baseline", retry=retry)

    assert select(False) == "nav_baseline_001"
    assert select() == "nav_baseline_002"
    assert pilot.trial_name(tmp_path, "nav", "relcheck", retry=True) == "nav_relcheck_001"
    for key in zero:
        stats.write_text(json.dumps({"summary": {**zero, key: 1}}))
        assert select() == "nav_baseline_001"
    stats.write_text(json.dumps({"summary": zero}))
    transcript = trial / "log/agent_stdout.txt"
    transcript.write_text("partial")
    assert select() == "nav_baseline_001"
    transcript.unlink()
    (trial.parent / "nav_baseline_002").mkdir()
    assert select(False) == "nav_baseline_002"
    (trial / "evaluation").mkdir()
    assert select() == "nav_baseline_001"


def test_use_last_matching_rollout_and_distinguish_calls_from_cli_turns(tmp_path):
    log = tmp_path / "log"
    (log / "codex").mkdir(parents=True)
    counts = {"input_tokens": 120, "cached_input_tokens": 80, "output_tokens": 30}
    (log / "agent_stdout.txt").write_text(json.dumps({"type": "turn.completed", "usage": counts}))
    (tmp_path / "agent_stats.json").write_text(json.dumps({
        "summary": {"total_turns": 2, "session_count": 1}, "usage_units": [{}, {}]}))

    def snapshot(inputs):
        cumulative = {**counts, "input_tokens": inputs, "reasoning_output_tokens": 12}
        return json.dumps({"type": "event_msg", "payload": {
            "type": "token_count", "info": {"total_token_usage": cumulative}}}) + "\n"

    rollout = log / "codex/one.jsonl"
    rollout.write_text(snapshot(90) + snapshot(120) * 2)
    stats = pilot.trial_usage(tmp_path)
    assert stats["model_calls"] == stats["native_usage_units"] == 2
    assert stats["turns"] == stats["session_count"] == 1
    assert stats["reasoning_output_tokens"] == 12
    assert stats["total_tokens"] == 150 and stats["uncached_input_tokens"] == 40
    assert stats["rollout_matches_stdout"] and stats["usage_complete"]
    assert stats["estimated_usd"] is None
    rollout.write_text(snapshot(125))
    stats = pilot.trial_usage(tmp_path, {"input": 1, "cached_input": 1, "output": 2})
    assert not stats["usage_complete"] and stats["estimated_usd"] is None
    assert stats["reasoning_output_tokens"] is None


def test_empty_telemetry_is_observed_zero_and_only_successful_mutations_count(tmp_path):
    path = tmp_path / "tool.jsonl"
    path.touch()
    empty = pilot.tool_stats(path)
    assert empty["actions"] == {} and empty["check_invocations"] == 0
    path.write_text("".join(json.dumps({"action": op, "exit_code": int(fail), "elapsed_ms": 4}) + "\n"
                            for op, fail in [("create", False), ("update", True), ("unlink", False),
                                             ("check", True), ("verify", False)]))
    result = pilot.tool_stats(path)
    assert result["successful_mutations"] == {"create": 1, "update": 0, "delete": 1}
    assert result["check_invocations"] == 2 and result["check_elapsed_ms"] == 8
    assert result["elapsed_ms"] == 20 and result["nonzero_exits"] == 2


def test_official_rotation_counts_each_thread_once_and_requires_native_match(tmp_path):
    folder = tmp_path / "log/codex"
    folder.mkdir(parents=True)
    events = []
    for thread, tokens in [("a", 10), ("a", 30), ("b", 15), ("b", 18)]:
        counts = dict(input_tokens=tokens, cached_input_tokens=4, output_tokens=2,
                      reasoning_output_tokens=1)
        events.extend([{"type": "thread.started", "thread_id": thread},
                       {"type": "turn.completed", "usage": counts}])
        with (folder / f"{thread}.jsonl").open("a") as log:
            print(json.dumps({"type": "event_msg", "payload": {
                "type": "token_count", "info": {"total_token_usage": counts}}}), file=log)
    (tmp_path / "log/agent_stdout.txt").write_text("\n".join(map(json.dumps, events)))
    assert not pilot.trial_usage(tmp_path)["usage_complete"]
    (tmp_path / "resume_retry_state.json").write_text(json.dumps({
        "last_policy_decision": {"policy": "start_new_session"}}))
    row = pilot.trial_usage(tmp_path)
    assert row["usage_complete"] and row["rollout_matches_stdout"]
    assert row["total_tokens"] == 52 and row["reasoning_output_tokens"] == 2
    assert row["uncached_input_tokens"] == 40 and row["turns"] == 4
    (folder / "b.jsonl").write_text("")
    assert not pilot.trial_usage(tmp_path)["usage_complete"]
