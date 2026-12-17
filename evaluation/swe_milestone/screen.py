"""Organizer-only pre-run screening. Never export paths, test identities or solutions."""
from __future__ import annotations

import csv
from graphlib import TopologicalSorter
import json
import os
from pathlib import Path
import sys

from . import adapter, pilot


def summarize(parents, files, introduced, preserved):
    """Count opportunities over ordered graded pairs, allowing ungraded intermediates."""
    graded = set(introduced)
    if graded != set(preserved) or not graded <= parents.keys() <= files.keys():
        raise ValueError("Inconsistent milestone inputs")
    ancestors = {}
    pairs = repeat = partial = joint = direct = cross_dir = 0
    sources, targets, tests = set(), set(), set()
    for later in TopologicalSorter(parents).static_order():
        ancestors[later] = set(parents[later])
        for dependency in parents[later]:
            ancestors[later].update(ancestors[dependency])
        if later not in graded:
            continue
        for earlier in ancestors[later] & graded:
            pairs += 1
            retained = introduced[earlier] & preserved[later]
            overlap = files[earlier] & files[later]
            one_side = bool(overlap and overlap != files[earlier])
            repeat += bool(retained)
            partial += one_side
            if retained and one_side:
                joint += 1
                direct += earlier in parents[later]
                touched_dirs = {Path(p).parent for p in files[later]}
                cross_dir += any(Path(p).parent not in touched_dirs for p in files[earlier])
                sources.add(earlier)
                targets.add(later)
                tests.update(retained)
    return dict(active=len(parents), graded=len(graded), dependencies=sum(map(len, parents.values())),
                ordered_pairs=pairs, repeated_test_pairs=repeat, partial_file_pairs=partial,
                joint_pairs=joint, direct_joint_pairs=direct, unvisited_directory_pairs=cross_dir,
                earlier_milestones=len(sources),
                later_milestones=len(targets), distinct_repeated_ids=len(tests))


def inspect(repo):
    from harness.e2e import evaluator
    from harness.e2e.dag import DAGManager

    dag = DAGManager(repo / "dependencies.csv",
                     additional_dependencies_csv=repo / "additional_dependencies.csv")
    active = dag.all_milestones
    parents = {key: set(dag.reverse_adj_list.get(key, [])) for key in active}
    exclude = repo / "non-graded_milestone_ids.txt"
    ungraded = set(exclude.read_text(encoding="utf-8").split()) if exclude.exists() else set()
    with (repo / "milestones.csv").open(encoding="utf-8", newline="") as stream:
        files = {row["id"]: {p.strip() for p in row["touched_src_files"].split(";") if p.strip()}
                 for row in csv.DictReader(stream) if row["id"] in active}
    if evaluator.validate_workspace_filter_lists(repo):
        raise ValueError(f"Invalid waiver files in {repo.name}")
    added, kept = {}, {}
    for key in sorted(active - ungraded):
        path = repo / "test_results" / key / f"{key}_classification.json"
        view, _ = evaluator.select_classification(json.loads(path.read_text(encoding="utf-8")))
        excluded = evaluator.load_filter_list(repo, key) or {}

        def eligible(group):
            ids = evaluator._extract_test_ids(view[group])
            waived = evaluator.filter_list_test_ids(excluded.get("invalid_" + group, []))
            return set(ids) - waived

        added[key] = eligible("none_to_pass") | eligible("fail_to_pass")
        kept[key] = eligible("pass_to_pass")
    result = summarize(parents, files, added, kept)
    strong = {mid: {src for src in parents[mid]
                    if dag.dependencies_info[src, mid]["strength"].lower() == "strong"} for mid in active}
    result["strong_path_joint_pairs"] = summarize(strong, files, added, kept)["joint_pairs"]
    return result


def scan(home):
    harness, data = home / "SWE-Milestone", home / "SWE-Milestone-data"
    pilot.validate_revisions(harness, data)
    sys.path.insert(0, str(harness))
    rows = {p.parent.name: inspect(p.parent) for p in sorted(data.glob("*/milestones.csv"))}
    if (len(rows), sum(r["graded"] for r in rows.values()),
            sum(r["dependencies"] for r in rows.values())) != (7, 98, 110):
        raise ValueError("Incomplete SWE-Milestone v1.0.2 metadata")
    return dict(version=adapter.VERSION, data_revision=pilot.DATA_REV,
                harness_revision=adapter.UPSTREAM_REV, repositories=rows)


if __name__ == "__main__":
    default = adapter.PROJECT.parent / ".relcheck-milestone"
    print(json.dumps(scan(Path(os.environ.get("RELCHECK_MILESTONE_HOME", default))), indent=2))
