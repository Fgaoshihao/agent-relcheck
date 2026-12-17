"""Synthetic checks only. SCBench fixtures and grading data stay outside the repo."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from evaluation.slop_code.grade import Capture, InvalidRun


def record(checkpoint, rows):
    capture = Capture(checkpoint)
    items = []
    for origin, marker, outcome in rows:
        path = Path(f"test_checkpoint_{origin}.py")
        nodeid = f"{path}::test_{marker}"
        items.append(SimpleNamespace(path=path, nodeid=nodeid, get_closest_marker=marker.__eq__))
        capture.pytest_runtest_logreport(
            SimpleNamespace(when="call", nodeid=nodeid, outcome=outcome)
        )
    capture.pytest_collection_finish(SimpleNamespace(items=items))
    return capture


def test_regression_keeps_case_identity_and_separates_current_success():
    initial = record(1, [(1, "basic", "passed")]).summary(0)
    later = record(2, [(1, "basic", "failed"), (2, "basic", "passed")]).summary(1)
    assert later["case_ids"]["failed"] == initial["case_ids"]["passed"]
    assert later["strict"] is False
    assert later["core"] and later["iso"]
    assert later["regression"] == {"passed": 0, "failed": 1, "total": 1}


def test_only_unmarked_current_tests_count_toward_core():
    result = record(1, [(1, "basic", "passed"), (1, "functionality", "failed"),
                        (1, "error", "failed"), (1, "other", "skipped")]).summary(1)
    assert result["core"] and not result["iso"] and not result["strict"]
    assert result["total"] == result["current"] == {"passed": 1, "failed": 2, "total": 3}
    assert result["current_core"]["total"] == 1


def test_missing_or_interrupted_suite_is_infrastructure_failure():
    with pytest.raises(InvalidRun):
        record(2, [(2, "basic", "passed")]).summary(0)
    with pytest.raises(InvalidRun):
        record(1, [(1, "basic", "passed")]).summary(2)
