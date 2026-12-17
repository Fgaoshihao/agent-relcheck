"""Check shared stdout advisories through an irrigation controller's saved review."""
import json

import pytest

from relcheck import git
from relcheck.cli import main


QUESTION = "Should recent rainfall prevent irrigation?"
BEFORE = """def water_budget(bed):
    return bed.area * 2

def open_valve(bed):
    return bed.pump.start(water_budget(bed))

def morning_cycle(bed):
    return open_valve(bed)

def rain_delay(bed):
    return bed.rain > 2

def frost_lock(bed):
    return bed.temperature < 1
"""
EXTRA = """
def heat_wave(bed):
    return open_valve(bed)
"""
PRINT = "    print('private-bed-id', bed.number)\n"


def add_output(statement):
    return BEFORE.replace("    return bed.pump", statement + "    return bed.pump")


@pytest.fixture
def garden(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RELCHECK_EVENTS", raising=False)
    git._run(tmp_path, ["init", "-q"])
    source = tmp_path / "garden.py"
    source.write_text(BEFORE)

    def cli(*args):
        assert main(list(args)) == 0
        return capsys.readouterr().out

    cli("init", "--no-hook", "--no-discover", "--no-llm")

    def review(symbol="open_valve"):
        cli("create", f"garden.py::{symbol}", "garden.py::rain_delay", QUESTION, "--type", "review")
        return source, cli

    return review


def test_output_in_reviewed_function_is_advisory_once(garden):
    source, cli = garden()
    source.write_text(add_output(PRINT) + EXTRA)
    text = cli("check")
    assert text.count("Shared output") == 1
    assert all(part in text for part in ("garden.py::open_valve:5", "morning_cycle", "heat_wave"))
    assert "private-bed-id" not in text
    assert text.count(QUESTION) == 1 and "REVIEW graph:e1" in text
    assert text.count("changed:") == 1 and "changed: garden.py::open_valve:" in text
    assert "Shared output" not in cli("check", "--review")
    assert len(json.loads(cli("list", "--json"))) == 1


def test_output_via_wrapper_in_caller_does_not_trigger_review(garden):
    source, cli = garden("water_budget")
    source.write_text(add_output("    announce(bed)\n") + EXTRA + "\ndef announce(bed):\n" + PRINT)
    text = cli("check")
    assert text.count("Shared output") == 1
    assert all(part in text for part in ("garden.py::open_valve:5", "morning_cycle", "heat_wave"))
    assert "private-bed-id" not in text
    assert "0 of 1 triggered" in text and "REVIEW graph:" not in text
    assert "Shared output" not in cli("check")


def test_json_only_attributes_the_actual_endpoint_change(garden):
    source, cli = garden()
    source.write_text(add_output(PRINT) + EXTRA)
    raw = cli("check", "--json")
    result, = json.loads(raw)
    assert result["review"] and result["status"] == "warn"
    assert result["changed"] == ["garden.py::open_valve:4-6"]
    assert all(part not in raw for part in ("Shared output", "private-bed-id", "heat_wave", "morning_cycle"))
    assert json.loads(cli("check", "--json")) == []


@pytest.mark.parametrize(("symbol", "after"), [
    ("open_valve", add_output("    if bed.debug:\n    " + PRINT) + EXTRA),
    ("open_valve", BEFORE + EXTRA.replace("    return", PRINT + "    return")),
    ("open_valve", add_output(PRINT).replace("return open_valve(bed)", "return None") + EXTRA),
    ("frost_lock", add_output(PRINT) + EXTRA),
], ids=["guarded", "new-caller-only", "no-retained-caller", "unrelated-review"])
def test_no_advisory_without_shared_output_near_review(garden, symbol, after):
    source, cli = garden(symbol)
    source.write_text(after)
    assert "Shared output" not in cli("check")


@pytest.mark.parametrize("statement,channel", [
    ("sys.stdout.write(bed.label)", "stdout"),
    ("print(bed, file=sys.stderr)", "stderr"),
    ("sys.stderr.writelines(bed.errors)", "stderr"),
])
def test_new_output_before_an_existing_print_reports_the_new_line(garden, statement, channel):
    source, cli = garden()
    source.write_text("import sys\n" + add_output(PRINT))
    cli("check")
    source.write_text("import sys\n" + add_output("    " + statement + "\n" + PRINT) + EXTRA)
    text = cli("check")
    assert f"garden.py::open_valve:6 adds {channel}" in text
    assert "private-bed-id" not in text


@pytest.mark.parametrize("after", [
    add_output("    print(bed, file=bed.log)\n") + EXTRA,
    add_output(PRINT).replace("def open_valve(bed):", "def open_valve(bed, print=log):") + EXTRA,
    add_output(PRINT) + EXTRA.replace("heat_wave(bed)", "heat_wave(bed, open_valve)"),
    add_output(PRINT) + EXTRA.replace("return open_valve(bed)", "return lambda: open_valve(bed)"),
    add_output("    def nested():\n        print(bed)\n") + EXTRA,
    add_output("    return bed\n" + PRINT) + EXTRA,
    add_output(PRINT) + EXTRA + "\ndef print(*args): pass\n",
    add_output("    report(bed)\n") + EXTRA + "\ndef report(bed):\n    if bed.debug: print(bed)\n",
])
def test_unproven_console_writes_or_calls_stay_quiet(garden, after):
    source, cli = garden()
    source.write_text(after)
    assert "Shared output" not in cli("check")


def test_report_requires_a_new_effect_and_works_for_existing_functions(garden):
    source, cli = garden()
    source.write_text(add_output(PRINT) + EXTRA.replace("return open_valve(bed)", "return None"))
    cli("check")
    source.write_text(add_output(PRINT) + EXTRA)
    assert "Shared output" not in cli("check")
    source.write_text(BEFORE + EXTRA.replace("return open_valve(bed)", "return None"))
    cli("check")
    source.write_text(add_output(PRINT) + EXTRA)
    assert "Shared output" in cli("check")


def test_old_endpoint_remains_visible_when_other_endpoint_triggers(garden):
    source, cli = garden("water_budget")
    source.write_text(add_output(PRINT).replace("rain > 2", "rain > 3") + EXTRA)
    text = cli("check")
    assert "Shared output" in text and text.count(QUESTION) == 1


def test_new_review_does_not_claim_changes_from_before_registration(garden, tmp_path):
    (tmp_path / "garden.py").write_text(add_output(PRINT) + EXTRA)
    _, cli = garden()
    assert "Shared output" not in cli("check", "--review")


def test_first_check_compares_edits_after_registration(garden, tmp_path):
    (tmp_path / "garden.py").write_text("# already edited\n" + BEFORE)
    source, cli = garden()
    source.write_text("# already edited\n" + add_output(PRINT) + EXTRA)
    text = cli("check", "--review")
    assert text.count("Shared output") == 1
    assert "open_valve:6" in text and "morning_cycle" in text
    assert "Shared output" not in cli("check", "--review")


def test_registration_already_includes_new_caller(garden, tmp_path):
    (tmp_path / "garden.py").write_text(BEFORE + EXTRA)
    source, cli = garden()
    source.write_text(add_output(PRINT) + EXTRA)
    assert "Shared output" not in cli("check", "--review")


def test_two_registration_times_share_one_advisory(garden):
    source, cli = garden()
    source.write_text("# before second review\n" + BEFORE)
    cli("create", "garden.py::water_budget", "garden.py::rain_delay", "Limit?", "--type", "review")
    source.write_text("# before second review\n" + add_output(PRINT) + EXTRA)
    text = cli("check", "--review", "graph:e2")
    assert text.count("Shared output") == 1
    assert text.count(QUESTION) == 1 and text.count("Limit?") == 1


def test_shared_output_limit_and_no_execution(garden, tmp_path):
    source, cli = garden()
    helpers = "".join(
        f"\ndef reserve{i}(bed):\n    return open_valve(bed)\n"
        f"def day{i}(bed):\n    return reserve{i}(bed)\n" for i in range(6))
    source.write_text(BEFORE + helpers)
    cli("check")
    helpers = helpers.replace("    return open_valve", PRINT + "    return open_valve")
    new = "".join(f"\ndef night{i}(bed):\n    return reserve{i}(bed)\n" for i in range(6))
    source.write_text(BEFORE + helpers + new + "open('executed', 'w').close()\n")
    text = cli("check")
    assert text.count("Shared output") == 3
    assert not (tmp_path / "executed").exists()
