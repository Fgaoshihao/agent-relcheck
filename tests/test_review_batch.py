"""A named design review supplements the normal incremental check."""
import json

import pytest

from relcheck import git
from relcheck.cli import main


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RELCHECK_EVENTS", raising=False)
    git._run(tmp_path, ["init", "-q"])
    for name in ("writer", "reader", "policy", "backup"):
        (tmp_path / f"{name}.txt").write_text("original\n")

    def call(*args, code=0):
        try:
            result = main(list(args))
        except SystemExit as exc:
            result = exc.code
        captured = capsys.readouterr()
        assert result == code, captured.err
        if code == 2:
            assert captured.err.strip()
        return captured.out

    call("init", "--no-hook", "--no-discover", "--no-llm")
    return call


def test_named_reviews_deduplicate_and_preserve_trigger_attribution(cli, tmp_path, monkeypatch):
    for name in ("reader", "policy", "backup"):
        cli("create", "writer.txt", f"{name}.txt", f"Keep {name} compatible?", "--type", "review")
    assert json.loads(cli("check", "--json")) == []
    events = tmp_path / "events.jsonl"
    monkeypatch.setenv("RELCHECK_EVENTS", str(events))
    (tmp_path / "reader.txt").write_text("changed\n")
    rows = json.loads(cli("check", "--json", "--review", "graph:e1",
                          "--review", "graph:e2", "--review", "graph:e1"))
    assert sorted(row["edge"] for row in rows) == ["e1", "e2"]
    assert all(row["review"] and row["status"] == "warn" for row in rows)
    assert {row["check"] for row in rows} == {"Keep reader compatible?", "Keep policy compatible?"}
    event = json.loads(events.read_text())
    assert event["action"] == "check" and event["mode"] == "worktree"
    assert len(event["results"]) == 2
    assert all(row["review"] for row in event["results"])
    assert {row["id"]: row["section_changed"] for row in event["results"]} == {
        "graph:e1": True, "graph:e2": False,
    }
    assert json.loads(cli("check", "--json")) == []


def test_sole_review_does_not_suppress_an_unrelated_failure(cli, tmp_path):
    cli("create", "writer.txt", "reader.txt", "Keep old input?", "--type", "review")
    cli("create", "policy.txt", "backup.txt", "exists:required.txt", "--type", "static")
    required = tmp_path / "required.txt"
    required.write_text("ready\n")
    cli("check")
    assert json.loads(cli("check", "--json")) == []
    review, = json.loads(cli("check", "--review", "--json"))
    assert review["edge"] == "e1" and review["review"] and not review["changed"]
    required.unlink()
    (tmp_path / "policy.txt").write_text("changed\n")
    rows = json.loads(cli("check", "--review", "--json", code=1))
    assert {row["edge"]: row["status"] for row in rows} == {"e1": "warn", "e2": "fail"}


def test_requested_review_preserves_unrelated_change_location(cli, tmp_path):
    cli("create", "writer.txt", "reader.txt", "Keep old input?", "--type", "review")
    (tmp_path / "backup.txt").write_text("changed\n")
    text = cli("check", "--review")
    assert "REVIEW graph:e1" in text and "changed:" not in text
    assert "Changes without a graph trigger: backup.txt:1" in text
    assert "backup.txt" not in cli("check", "--review")


def test_invalid_review_does_not_consume_pending_change(cli, tmp_path):
    cli("check", "--review", code=2)
    cli("create", "writer.txt", "reader.txt", "Keep old input?", "--type", "review")
    cli("create", "policy.txt", "backup.txt", "exists", "--type", "static")
    cli("create", "writer.txt", "backup.txt", "Keep backup?", "--type", "review")
    cli("check")
    (tmp_path / "reader.txt").write_text("changed\n")
    cli("check", "--review", code=2)
    cli("check", "--review", "graph:e1", "--review", "graph:e2", code=2)
    cli("check", "--review", "graph:missing", code=2)
    cli("check", "--review", "graph:e1", "--staged", code=2)
    row, = json.loads(cli("check", "--json"))
    assert row["edge"] == "e1" and row["changed"]
