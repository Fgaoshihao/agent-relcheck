"""The optional list outline is scoped, read-only source navigation."""
import re
from pathlib import Path

import pytest

from relcheck import git
from relcheck.cli import main


QUESTION = "When can the old format be retired?"
SOURCE = """def publish():
    return 'body_marker'
def cleanup():
    pass
def retry_delivery():
    pass
class Queue:
    def flush_pending(self):
        pass
open('executed', 'w').close()
"""


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    monkeypatch.delenv("RELCHECK_EVENTS", raising=False)
    git._run(repo, ["init", "-q"])
    (repo / "jobs.py").write_text(SOURCE)
    (repo / "other.py").write_text("def unrelated_function(): pass\n")

    def call(*args):
        assert main(list(args)) == 0
        return capsys.readouterr().out

    call("init", "--no-hook", "--no-discover", "--no-llm")
    call("create", "jobs.py::publish", "jobs.py::cleanup", QUESTION, "--type", "review")
    return call


def test_outline_adds_only_related_file_symbols_and_lines(cli):
    assert "retry_delivery" not in cli("list")
    output = cli("list", "--outline")
    assert QUESTION in output and "graph:e1" in output
    for name, line in [("retry_delivery", 5), ("flush_pending", 8)]:
        assert any(name in row and re.search(rf"\b{line}\b", row) for row in output.splitlines())
    assert "unrelated_function" not in output and "body_marker" not in output
    assert not Path("executed").exists()


def test_invalid_syntax_preserves_question_and_json_is_exclusive(cli):
    Path("jobs.py").write_text("def broken(:\n")
    assert QUESTION in cli("list", "--outline")
    with pytest.raises(SystemExit) as error:
        main(["list", "--json", "--outline"])
    assert error.value.code == 2


def test_outline_limits_files_symbols_and_source_size(cli):
    for i in range(1, 4):
        source = f"module{i}.py"
        Path(source).write_text(f"def job{i}(): pass\n")
        cli("create", "jobs.py::publish", f"{source}::job{i}", QUESTION, "--type", "review")
    output = cli("list", "--outline")
    assert "job1:1-1" in output and "job2:1-1" in output
    assert "… more files" in output
    source = Path("jobs.py")
    source.write_text("".join(f"def task_{i}(): pass\n" for i in range(500)))
    output = cli("list", "--outline")
    assert "task_0:1-1" in output and "task_499" not in output and "…" in output
    source.write_text("def huge(): pass\n#" + " " * 262144)
    assert "huge" not in cli("list", "--outline")


def test_outline_does_not_follow_external_source_link(cli, tmp_path, monkeypatch):
    outside = tmp_path / "outside.py"
    outside.write_text("def outside_only(): pass\n")
    source = Path("jobs.py")
    source.unlink()
    try:
        source.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")
    original = Path.open

    def guard(path, *args, **kwargs):
        assert path.resolve() != outside
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guard)
    output = cli("list", "--outline")
    assert QUESTION in output and "outside_only" not in output
