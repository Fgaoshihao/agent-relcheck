"""End-to-end CLI and Python lifecycle, no external model or project hooks."""
import json
import subprocess

import pytest

import relcheck
from relcheck.cli import main
from relcheck.engine import Engine


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.chdir(root)
    for args in (["init", "-q"], ["config", "user.email", "test@example.invalid"],
                 ["config", "user.name", "Offline test"]):
        subprocess.run(["git", *args], check=True)
    for filename in ("a.md", "b.md", "c.md"):
        (root / filename).write_text(filename)
    (root / "check.py").write_text("print('sensitive output')\n")
    subprocess.run(["git", "add", "."], check=True)
    subprocess.run(["git", "commit", "-qm", "start"], check=True)
    Engine(root).init(discover=False, use_llm=False)
    return root


def test_mixed_selection_lifecycle_and_events(project, monkeypatch, capsys):
    log = project.parent / "calls.jsonl"
    monkeypatch.setenv("RELCHECK_EVENTS", str(log))
    assert main(["create", "a.md", "b.md", "check.py", "--id", "one"]) == 0
    assert main(["create", "a.md", "c.md", "exists:missing", "--type", "static"]) == 0
    capsys.readouterr()
    assert main(["list", "--json"]) == 0
    one, other = json.loads(capsys.readouterr().out)
    assert one["id"] == "toml:one"
    key = other["id"]
    assert key.startswith("graph:")
    assert main(["verify", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert [(r["id"], r["status"]) for r in report["results"]] == [("one", "pass"), (key, "fail")]
    assert main(["update", key, "--check", "exists:b.md"]) == 0
    assert main(["update", "toml:one", "--to", "c.md", "--watch", "b.md"]) == 0
    assert relcheck.list_relations()[0]["target"] == "c.md"
    assert main(["verify", "--edge", key, "--brief"]) == 0
    assert main(["verify", "--edge", "toml:one", "--brief"]) == 0
    assert main(["delete", "one"]) == 0
    assert main(["verify", "--brief"]) == 0
    assert main(["delete", key]) == 0
    assert relcheck.list_relations() == []
    assert (project / "check.py").is_file()
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert [row["action"] for row in events] == [
        "create", "create", "list", "verify", "update", "update",
        "verify", "verify", "delete", "verify", "delete",
    ]
    assert events[3]["results"][1]["status"] == "fail"
    assert "sensitive output" not in log.read_text()


def test_ambiguous_id_never_deletes_either(project):
    key = relcheck.create("a.md", "c.md", "exists", check_type="static").split(":")[1]
    relcheck.create("a.md", "b.md", "check.py", id=key)
    with pytest.raises(ValueError, match="重名"):
        relcheck.delete(key)
    assert len(relcheck.list_relations()) == 2
    relcheck.delete("graph:" + key)
    assert relcheck.list_relations()[0]["id"] == "toml:" + key


def test_broken_manifest_does_not_hide_graph_failure(project, capsys):
    (project / "relations.toml").write_text("invalid")
    relcheck.create("a.md", "c.md", "exists:missing", check_type="static")
    assert main(["verify", "--json"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["error"] and report["summary"]["fail"] == 1


def test_both_hooks_check_both_staged_stores(project, monkeypatch):
    from pathlib import Path
    monkeypatch.setenv("PYTHONPATH", str(Path(relcheck.__file__).resolve().parents[1]))
    relcheck.create("a.md", "b.md", "check.py", id="one")
    key = relcheck.create("a.md", "c.md", "exists:missing", check_type="static")
    subprocess.run(["git", "add", "."], check=True)
    assert main(["setup"]) == 0
    relcheck.update(key, check="exists:b.md")   # an unstaged fix must not pass
    trial = subprocess.run(["git", "commit", "-qm", "bad-graph"], capture_output=True)
    assert trial.returncode and key.encode() in trial.stderr
    assert main(["setup", "--remove"]) == 0
    assert main(["hook", "--install"]) == 0
    (project / "check.py").write_text("raise SystemExit(1)\n")
    subprocess.run(["git", "add", "."], check=True)
    (project / "relations.toml").unlink()  # unstaged removal must not disable the hook
    trial = subprocess.run(["git", "commit", "-qm", "bad-script"], capture_output=True)
    assert trial.returncode and b"one" in trial.stderr


def test_graph_only_setup_and_staged_verify_ignore_unstaged_unlink(project, capsys):
    key = relcheck.create("a.md", "c.md", "exists", check_type="static")
    assert main(["setup"]) == 0
    subprocess.run(["git", "add", "."], check=True)
    relcheck.delete(key)
    capsys.readouterr()
    assert main(["verify", "--staged", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert [(row["id"], row["status"]) for row in report["results"]] == [(key, "pass")]
