"""Offline cross-milestone counts for the archived pair. Never emit test IDs."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sys

from . import adapter, pilot


def _pinned(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Saved input does not match the scoring record")
    return json.loads(data)


def outcomes(repo, trial, mid, row):
    """Recover P2P success IDs with the original evaluator, retaining official exclusions."""
    from harness.e2e import evaluator as ev

    info = row["scoring_identity"]
    payload = _pinned(repo / "e2e_trial" / trial / "evaluation" / mid / info["payload_path"],
                      info["payload_sha256"])
    data = _pinned(repo / "test_results" / mid / info["classification_file"],
                   info["classification_sha256"])
    classification, _ = ev.select_classification(data)
    framework = info["framework"]
    policy = info["policy"]
    normalizer = ev.TestIdNormalizer(framework=framework, enable_normalization=True)
    opts = dict(framework=framework, policy=policy, normalizer=normalizer)
    idx = ev._build_scoring_indexes(payload, **opts)
    raw = ev._extract_test_ids(classification["pass_to_pass"])
    required = set(ev._dedupe_by_normalization(raw, normalizer))
    passed, missing, ambiguous = set(), set(), set()
    for test in required:
        outcome, match = ev._lookup_scoring_match(
            test, outcomes=idx.exact, normalized_groups=idx.normalized_groups,
            java_moduleless_groups=idx.java_moduleless_groups, **opts)
        key = ev.normalize_scoring_nodeid(test, framework, policy=policy)
        if match != "exact" or len(idx.raw_by_canonical.get(key, [])) != 1:
            ambiguous.add(test)
        if outcome == "passed":
            passed.add(test)
        elif outcome not in {"failed", "error"}:
            missing.add(test)
    # The filtered grader may remove failures. Never add them back to the comparison.
    statuses = row["tests_status"]
    failed = set(statuses["PASS_TO_PASS"]["failure"])
    summary = row["test_summary"]
    if (not failed <= required - passed - missing
            or len(passed) != summary["pass_to_pass_achieved"]
            or len(failed) != summary["pass_to_pass_failed"]
            or len(missing) != summary["pass_to_pass_missing"]
            or len(passed | failed | missing) != summary["pass_to_pass_required"]):
        raise ValueError(f"{mid} does not reconcile with its official summary")
    solved = set(statuses["NONE_TO_PASS"]["success"] + statuses["FAIL_TO_PASS"]["success"])
    return solved, passed, failed, missing, ambiguous


def transitions(steps):
    """Match identical classification IDs in observed submission order, once per distinct test."""
    previous, solved, failures, ambiguous = set(), set(), set(), set()
    retested, regressed, revisited, observed, lost = set(), set(), set(), set(), set()
    by_step = {}
    for mid, (new, passed, failed, missing, uncertain) in steps:
        ambiguous.update(uncertain)
        seen = passed | failed
        retested.update(previous & seen)
        switches = previous & failed
        revisited.update(solved & (seen | missing))
        observed.update(solved & seen)
        lost.update(solved & failed)
        by_step[mid] = dict(explicit_failures=len(failed), earlier_pass=len(switches),
                            first_observed_reversal=len(switches - regressed))
        regressed.update(switches)
        failures.update(failed)
        previous.update(passed | new)
        solved.update(new)
    return dict(unique_failed=len(failures), earlier_pass_retested=len(retested),
                earlier_pass_then_failed=len(regressed), uncertain_reversals=len(regressed & ambiguous),
                solved_new_or_fixed=len(solved), later_required=len(revisited),
                later_observed=len(observed), later_missing_only=len(revisited - observed),
                later_explicit_failure=len(lost), by_submission=by_step), regressed


def audit(home):
    archive = json.loads(Path(__file__).with_name("navidrome-ab.json").read_text(encoding="utf-8"))
    harness, data = home / "SWE-Milestone", home / "SWE-Milestone-data"
    sys.path.insert(0, str(harness))
    from harness.e2e import collect_results

    task = pilot.inspect_task(harness, data)
    repo = data / adapter.REPO
    report, shared = {}, []
    for arm in pilot.ARMS:
        name = archive["trials"][arm]
        saved = archive["arms"][arm]
        rows, _ = collect_results.load_e2e_results(repo, name)
        tags = saved["timing"]["tag_detections"]
        if set(tags) != set(task["classifications"]) or saved["status"] != "complete":
            raise ValueError("Expected all nine submissions")
        steps = []
        for mid in sorted(tags, key=lambda m: datetime.fromisoformat(tags[m])):
            if rows[mid]["test_summary"] != saved["milestones"][mid]["tests"]:
                raise ValueError(f"Archived summary changed for {mid}")
            steps.append((mid, outcomes(repo, name, mid, rows[mid])))
        report[arm], regressions = transitions(steps)
        shared.append(regressions)
    report["same_reversals_in_both"] = len(set.intersection(*shared))
    trial = repo / "e2e_trial" / archive["trials"]["relcheck"]
    event_path = trial / "relcheck-events.jsonl"
    digest = archive["arms"]["relcheck"]["evidence_sha256"][event_path.name]
    if hashlib.sha256(event_path.read_bytes()).hexdigest() != digest:
        raise ValueError("Archived tool events changed")
    tool = pilot.tool_stats(event_path)
    if not tool or tool.get("invalid"):
        raise ValueError("Missing or invalid tool events")
    parcel = Path(__file__).resolve().parents[1] / "parcel-pilot" / "observations.json"
    events = json.loads(parcel.read_text(encoding="utf-8"))["events"]
    report["graph_usage"] = {"navidrome": tool["graph_usage"], "parcel": pilot.graph_usage(events)}
    return report


if __name__ == "__main__":
    default = adapter.PROJECT.parent / ".relcheck-milestone"
    print(json.dumps(audit(Path(os.environ.get("RELCHECK_MILESTONE_HOME", default))), indent=2))
