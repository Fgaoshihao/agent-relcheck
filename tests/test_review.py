"""Design reminders are advisory and contain no executable checks."""
import json

import pytest

from relcheck import git
from relcheck.checks.llm_judge import LLMJudgeRunner
from relcheck.cli import main


PREMISE = "With split shipments, should notifications still be per order?"
CODE = """def group_key(item):
    return item.order_id


def dispatch(item):
    return notify_once(group_key(item))


def unrelated():
    return 0
"""


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RELCHECK_EVENTS", raising=False)
    git._run(tmp_path, ["init", "-q"])
    (tmp_path / "routes.py").write_text(CODE)
    (tmp_path / "policy.txt").write_text("one shipment\n")

    def call(*args):
        assert main(list(args)) == 0
        return capsys.readouterr().out

    call("init", "--no-hook", "--no-discover", "--no-llm")
    return call


def register(cli, premise=PREMISE, *extra):
    cli("create", "routes.py::group_key", "routes.py::dispatch", premise, "--type", "review", *extra)
    row, = json.loads(cli("list", "--json"))
    assert (row["type"], row["check"]) == ("review", premise)
    assert "PASS" not in cli("check")
    assert json.loads(cli("check", "--json")) == []


def test_same_file_review_reappears_once_per_endpoint_change(cli, tmp_path):
    register(cli)
    path = tmp_path / "routes.py"
    code = CODE.replace("return 0", "return 1")
    path.write_text(code)
    assert json.loads(cli("check", "--json")) == []

    code = code.replace("order_id", "parcel_id")
    path.write_text(code)
    text = cli("check")
    assert "PASS" not in text
    assert all(part in text for part in (PREMISE, "routes.py", "group_key", "dispatch"))
    assert json.loads(cli("check", "--json")) == []
    path.write_text(code.replace("notify_once", "notify_each"))
    raw = cli("check", "--json")
    result, = json.loads(raw)
    assert result["status"] == "warn"
    assert all(part in raw for part in (PREMISE, "routes.py", "group_key", "dispatch"))
    assert json.loads(cli("check", "--json")) == []


def test_text_list_gives_symbols_and_question_without_changing_json(cli):
    register(cli)
    output = cli("list")
    assert all(part in output for part in (PREMISE, "routes.py::group_key:1-2", "routes.py::dispatch:5-6"))
    row, = json.loads(cli("list", "--json"))
    assert row["source"] == "routes.py:1-2" and row["target"] == "routes.py:5-6"


def test_watched_policy_change_surfaces_premise(cli, tmp_path):
    register(cli, PREMISE, "--watch", "policy.txt:1")
    (tmp_path / "policy.txt").write_text("multiple shipments\n")
    text = cli("check")
    assert PREMISE in text and "policy.txt" in text
    assert json.loads(cli("check", "--json")) == []


def test_review_never_invokes_a_script_or_judge(cli, tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("review must not invoke the LLM judge")

    monkeypatch.setattr(LLMJudgeRunner, "run", forbidden)
    (tmp_path / "probe.py").write_text("from pathlib import Path\nPath('executed').touch()\n")
    register(cli, "probe.py")
    (tmp_path / "routes.py").write_text(CODE.replace("order_id", "parcel_id"))
    assert "probe.py" in cli("check")
    assert not (tmp_path / "executed").exists()


def test_brief_keeps_the_actual_question_and_review_is_advisory(cli):
    question = "A long-lived premise. " * 9 + PREMISE
    register(cli, question)
    assert json.loads(cli("list", "--json"))[0]["blocking"] is False
    text = cli("verify", "--edge", "graph:e1", "--brief")
    assert PREMISE in text and "无自动结论" in text
    assert "检查脚本" not in cli("verify", "--edge", "graph:e1")


def test_adjacent_edit_does_not_request_a_decision(cli, tmp_path):
    register(cli)
    (tmp_path / "routes.py").write_text(CODE.replace("order_id\n\n", "order_id\n# a note\n"))
    assert json.loads(cli("check", "--json")) == []


def test_review_event_is_not_a_pass_or_an_executable_check(cli, tmp_path, monkeypatch):
    from evaluation.swe_milestone.pilot import graph_usage

    register(cli)
    events = tmp_path / "events.jsonl"
    monkeypatch.setenv("RELCHECK_EVENTS", str(events))
    (tmp_path / "routes.py").write_text(CODE.replace("order_id", "parcel_id"))
    cli("check")
    cli("verify", "--edge", "graph:e1", "--brief")
    rows = [json.loads(line) for line in events.read_text().splitlines()]
    assert PREMISE not in events.read_text()
    assert all(row["results"][0]["review"] and row["results"][0]["status"] == "warn" for row in rows)
    assert graph_usage(rows)["phases"] == {"review_changed": 1, "review_requested": 1}


def test_deleted_review_file_remains_nonblocking(cli, tmp_path):
    register(cli)
    (tmp_path / "routes.py").unlink()
    result, = json.loads(cli("check", "--json"))
    assert result["status"] == "warn" and len(result["missing"]) == 2
    assert json.loads(cli("check", "--json")) == []
    cli("delete", "graph:e1")
    assert json.loads(cli("list", "--json")) == []


def test_added_parallel_path_suggests_old_premise_without_fabricating_a_hit(cli, tmp_path):
    source = tmp_path / "routes.py"
    body = "    prepare(item)\n    client.send(item)\n    audit(item)\n"
    source.write_text(CODE + "\ndef send(item):\n" + body)
    cli("check")
    cli("create", "routes.py::send", "routes.py::dispatch", PREMISE, "--type", "review")
    source.write_text(source.read_text() + "\ndef send_batch(item):\n" + body.replace("    ", "  "))
    report = cli("check")
    assert "0 of 1 triggered" in report and "REVIEW graph:" not in report
    assert "routes.py::send_batch" in report and "graph:e1" in report and PREMISE in report
    assert "parallel path" not in cli("check")
    assert len(json.loads(cli("list", "--json"))) == 1
    source.write_text(source.read_text().replace("  prepare(item)\n  client", "  prepare_copy(item)\n  client"))
    assert json.loads(cli("check", "--json")) == []
    source.write_text(source.read_text().replace("    audit(item)", "    audit_delivery(item)"))
    assert json.loads(cli("check", "--json"))[0]["review"] is True


def test_requested_review_preserves_parallel_path_hint_once(cli, tmp_path):
    source = tmp_path / "routes.py"
    body = "    prepare(item)\n    send(item)\n    audit(item)\n"
    source.write_text(CODE + "\ndef deliver(item):\n" + body)
    cli("check")
    cli("create", "routes.py::deliver", "routes.py::dispatch", PREMISE, "--type", "review")
    source.write_text(source.read_text() + "\ndef delayed(item):\n" + body)
    output = cli("check", "--review")
    assert output.count(PREMISE) == 1
    assert "Possible parallel path" in output and "routes.py::delayed" in output
    assert "REVIEW graph:e1" in output and "changed:" not in output
    assert "verify --edge" not in output and "Human report:" not in output


@pytest.mark.parametrize("extra", [
    "def retry(item):\n    client.send(item)\n    client.send(item)\n    audit(item)\n",
    "def retry(item):\n    prepare(another)\n    client.send(item)\n    audit(item)\n",
    "def broken(:\n",
])
def test_partial_or_invalid_additions_do_not_suggest_a_parallel_path(cli, tmp_path, extra):
    source = tmp_path / "routes.py"
    source.write_text(CODE + "\ndef send(item):\n    prepare(item)\n    client.send(item)\n    audit(item)\n")
    cli("check")
    cli("create", "routes.py::send", "routes.py::dispatch", PREMISE, "--type", "review")
    source.write_text(source.read_text() + "\n" + extra)
    report = cli("check")
    assert "parallel path" not in report
    if "broken" not in extra:
        assert "0 of 1 triggered" in report
