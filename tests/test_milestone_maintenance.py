"""Offline attribution by exact ID. No official test content or models needed."""
import json

from evaluation.swe_milestone import maintenance, pilot


def test_separate_prior_success_repeated_failure_and_missing():
    empty = set()
    steps = [
        ("later_number", ({"new1", "new2", "new3"}, {"existing"}, {"always_bad"}, empty, empty)),
        ("second", (empty, empty, {"existing", "always_bad"}, {"new1", "new2"}, empty)),
        ("third", (empty, {"new1"}, {"existing", "new3"}, {"new2"}, {"new3"})),
    ]
    result, reversals = maintenance.transitions(steps)
    assert reversals == {"existing", "new3"}
    assert result["unique_failed"] == 3
    assert result["earlier_pass_retested"] == 3
    assert result["earlier_pass_then_failed"] == 2
    assert result["uncertain_reversals"] == 1
    assert result["later_required"] == 3
    assert result["later_observed"] == 2
    assert result["later_missing_only"] == result["later_explicit_failure"] == 1
    assert result["by_submission"]["third"]["first_observed_reversal"] == 1
    assert "existing" not in json.dumps(result)


def test_usage_separates_definition_changes_retries_and_reuse(tmp_path):
    edge = "graph:e1"

    def action(op, code=0):
        return dict(action=op, id=edge, exit_code=code, elapsed_ms=1)

    def check(status, op="check", mode="worktree", **extra):
        result = dict(id=edge, status=status, **extra)
        return dict(action=op, exit_code=int(status != "pass"), elapsed_ms=2, mode=mode, results=[result])

    rows = [
        action("link"), check("pass", "verify"), check("pass", "verify"),
        action("update", 2), check("fail", section_changed=True), check("fail"), check("pass"),
        action("update"), check("pass"), check("pass", mode="staged"), check("pass"),
        dict(action="check", exit_code=0, elapsed_ms=1, results=[]),
        dict(action="check", exit_code=2, elapsed_ms=1),
        action("delete"), action("create"), check("pass"), check("pass", section_changed=False),
    ]
    path = tmp_path / "calls"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    result = pilot.tool_stats(path)["graph_usage"]
    assert result["phases"] == {
        "after_create": 2, "after_update": 1, "explicit_recheck": 1, "staged": 1,
        "incremental_after_nonpass": 2, "incremental_after_pass": 3,
    }
    assert result["incremental_outcomes"] == {"fail": 1, "pass": 2}
    assert result["incremental_triggers"] == {"section": 1, "unknown": 1, "other": 1}
    assert result["empty_checks"] == 1
    assert "graph:e1" not in json.dumps(result)


def test_missing_history_and_manifest_do_not_count_as_graph_reuse():
    usage = pilot.graph_usage([dict(action="check", exit_code=0, results=[
        dict(id="toml:a", status="pass"), dict(id="graph:e2", status="fail"),
        dict(status="fail"),
    ])])
    assert usage["phases"] == {"unknown_history": 1}
    assert not usage["incremental_outcomes"]
