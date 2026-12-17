"""Check candidate selection and dry runs without actual benchmark inputs."""
import json
from unittest.mock import patch

import pytest

from evaluation.swe_milestone import adapter, pilot, screen


def test_screen_requires_order_partial_overlap_and_retained_requirement():
    parents = {"early": set(), "bridge": {"early"}, "later": {"bridge"},
               "parallel": set(), "all": {"early"}, "different": {"early"}}
    files = {m: {"a/x"} for m in parents}
    files["early"] = files["all"] = {"a/x", "b/y"}
    added = {k: set() for k in parents if k != "bridge"}
    added["early"] = {"repeated_private_id"}
    kept = {k: {"repeated_private_id"} for k in added}
    kept["different"] = {"different_requirement"}
    row = screen.summarize(parents, files, added, kept)
    assert (row["active"], row["graded"], row["ordered_pairs"]) == (6, 5, 3)
    assert row["repeated_test_pairs"] == row["partial_file_pairs"] == 2
    assert row["joint_pairs"] == row["unvisited_directory_pairs"] == 1
    assert row["direct_joint_pairs"] == 0
    assert "repeated_private_id" not in json.dumps(row)
    assert "a/x" not in json.dumps(row)


def test_repeated_id_across_two_later_milestones_counted_once():
    parents = {"a": set(), "b": {"a"}, "c": {"a", "b"}}
    files = {"a": {"x", "y"}, "b": {"x"}, "c": {"y"}}
    added = {"a": {"t"}, "b": set(), "c": set()}
    kept = {"a": set(), "b": {"t"}, "c": {"t"}}
    row = screen.summarize(parents, files, added, kept)
    assert row["earlier_milestones"] == row["distinct_repeated_ids"] == 1
    assert row["joint_pairs"] == row["later_milestones"] == 2
    assert row["unvisited_directory_pairs"] == 0


def test_sklearn_uses_same_project_and_distinct_image_names_for_both_arms(tmp_path):
    repo = adapter.PROJECTS["scikit-learn"]
    manifest = tmp_path / "manifests" / f"digests-{adapter.VERSION}.tsv"
    manifest.parent.mkdir()
    manifest.write_text("".join(f"swe-milestone/{repo}__{image}:{adapter.VERSION}\tall@sha256:example\n"
                                for image in ("base-offline", "m12.1")))
    images = pilot.required_images(tmp_path, ["M12.1"], "scikit-learn")
    assert len(images) == 2 and all(repo in k for k in images)
    with pytest.raises(ValueError):
        pilot.required_images(tmp_path, ["M12.1"])
    for arm in pilot.ARMS:
        cmd = adapter.command(harness=tmp_path, data_root=tmp_path, trial_name="dry_001", arm=arm,
                              model="gpt-6-luna", timeout=18000, project="scikit-learn", plan=True)
        args = adapter._args(cmd[2:])
        assert args.project == "scikit-learn" and args.plan and args.arm == arm
        assert "--milestones" not in cmd
    with patch.object(adapter.subprocess, "run") as run:
        adapter.probe("scikit-learn")
        assert f"swe-milestone/{repo}__base-offline:{adapter.VERSION}" in run.call_args.args[0]


def test_sklearn_rejects_selection_override_and_modified_resume(tmp_path):
    trial = tmp_path / "trial"
    trial.mkdir()
    content = {"milestones.csv": b"id,title\nM01,one\nM03,three\n",
               "dependencies.csv": b"source_id,target_id\nM01,M03\n"}
    for folder in (tmp_path, trial):
        for name, data in content.items():
            (folder / name).write_bytes(data)
    with patch.object(adapter.subprocess, "check_output", side_effect=lambda cmd: content[cmd[-1].split("/")[-1]]):
        assert adapter._check_selection(tmp_path, trial, True, "scikit-learn") == ["M01", "M03"]
        (trial / "dependencies.csv").write_bytes(b"")
        with pytest.raises(SystemExit, match="changed"):
            adapter._check_selection(tmp_path, trial, True, "scikit-learn")
        (tmp_path / "selected_milestone_ids.txt").write_text("M01\n")
        with pytest.raises(SystemExit, match="override"):
            adapter._check_selection(tmp_path, tmp_path / "new", False, "scikit-learn")
