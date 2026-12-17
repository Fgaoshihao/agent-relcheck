"""Model-free checks for the live WTForms driver, using a local disposable project."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from evaluation.long_chain import model, offline, series, solve, work
from evaluation.long_chain.relations import propose
from relcheck.engine import Engine
from relcheck.llm.client import BaseClient

PATH = "src/wtforms/fields.py"
ISSUE = "RadioField must forward required."
TEXT = "class RadioInput:\n    required = False\n\nclass RadioField:\n    widget = RadioInput()\n"
DONE = json.dumps({"done": True, "summary": "Done."})
EDIT = {"path": PATH, "old": "required = False", "new": "required = True"}


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "work"
    file = root / PATH
    file.parent.mkdir(parents=True)
    file.write_text(TEXT)
    work.git(root, "init", "-q")
    work.git(root, "add", ".")
    work.git(root, "commit", "-qm", "start")
    Engine(root).init(discover=False, use_llm=False)
    for module in (work, solve, series, model):
        monkeypatch.setattr(module, "CONF", tmp_path / "config.json")
    model.write(work.CONF, dict(model.read(Path(work.__file__).with_name("config.json")), steps=1))
    monkeypatch.setattr(solve, "prepare", lambda arm: root)
    monkeypatch.setattr(work, "issue_text", lambda step: ISSUE)
    monkeypatch.setattr(series, "issue_text", lambda step: ISSUE)
    monkeypatch.setattr(solve, "public", Mock(return_value=(True, "passed")))
    return root


def test_same_prompt_bounded_context_and_no_relation(project, monkeypatch):
    (project / "tests").mkdir()
    (project / "tests/test_public.py").write_text("PRIVATE_BODY")
    (project / "src/wtforms/other.py").write_text("class Other: pass\n")
    a = work.prompt(project, 1, "plain")
    assert a == work.prompt(project, 1, "relcheck")
    assert "relation" not in a and "class RadioInput" in a and "class RadioField" in a
    assert "tests/test_public.py" in a and "PRIVATE_BODY" not in a and "class Other" not in a
    assert work.context(project, 1, ISSUE) == work.context(project, 8, ISSUE)
    (project / "src/wtforms/large.py").write_text(
        "class Large:\n    text = " + repr("界" * 15000) + "\n    @staticmethod\n    def method(): return 3\n",
        encoding="utf-8")
    snippet = work.context(project, 1, "Large.method")
    assert "@staticmethod\n    def method(): return 3" in snippet and "界" not in snippet
    assert len(snippet[snippet.index("--- "):]) <= 12000
    monkeypatch.setattr(solve, "call", Mock(return_value=DONE))
    state = solve.solve("relcheck", 1)
    assert state["finished"] and state["rejected_actions"] == 0 and state["turns"] == 1
    solve.public.assert_not_called()


def test_context_under_aliased_worktree(project):
    alias = project.parent / "alias"
    try:
        alias.symlink_to(project, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks unavailable")
    assert work.files(alias) == work.files(project) == {PATH: project / PATH}


def test_finish_only_when_tests_pass(project, monkeypatch):
    answer = json.dumps(dict(edits=[EDIT], finish=True))
    monkeypatch.setattr(solve, "call", Mock(side_effect=[answer, answer, DONE]))
    assert solve.solve("plain", 1)["turns"] == 1
    (project / PATH).write_text(TEXT)
    solve.public.return_value = (False, "specific regression")
    state = solve.solve("relcheck", 2)
    assert state["turns"] == 2
    assert "specific regression" in solve.call.call_args.args[-1]
    with pytest.raises(ValueError):
        solve.parse_action(json.dumps(dict(edits=[EDIT], finish=1)))


def test_one_shot_correction_reverts_regression(project, monkeypatch):
    new = dict(EDIT, path="src/wtforms/new.py", old="")
    monkeypatch.setattr(solve, "call", Mock(return_value=json.dumps(dict(edits=[EDIT, new]))))
    solve.public.return_value = (False, "failed")
    state = solve.solve("relcheck", 1, "isolated correction")
    assert state["stopped"] == "public_test_failure"
    assert (project / PATH).read_text() == TEXT and not (project / new["path"]).exists()
    solve.solve("relcheck", 1, "isolated correction")
    solve.call.assert_called_once_with("relcheck", 1, "repair", "isolated correction")


class Reviewer(BaseClient):
    def __init__(self):
        self.count = 0
        self.errors = []

    def judge_cache_identity(self):
        return ("fixture",)

    def complete(self, prompt, system=""):
        self.count += 1
        return '{"ok":false,"confidence":0.95,"explanation":"Flag missing"}'


def test_public_contract_and_cached_failures(project):
    assert propose(project, 1, ISSUE) is None
    (project / PATH).write_text(TEXT.replace("False", "True"))
    series.snapshot(project, "initial.patch")
    pair = propose(project, 1, ISSUE)
    assert pair["from"] == PATH + "::RadioInput"
    assert pair["to"] == PATH + "::RadioField" and ISSUE in pair["rule"]
    client = Reviewer()
    results = series.check_graph(project, client, pair, automatic=True)
    failures = series.feedback(results + results)
    assert len(failures) == 1 and client.count == 1
    prompt = series.correction_prompt(project, failures)
    assert ISSUE in prompt and "required = True" in prompt and "Flag missing" in prompt
    again = series.check_graph(project, client, repair=True)
    assert again[0]["status"] == "fail" and not series.feedback(again) and client.count == 1


def test_constant_anchored_to_public_issue(project):
    (project / PATH).write_text(TEXT + "\nLIMIT = 5\n")
    series.snapshot(project, "initial.patch")
    pair = propose(project, 1, "Limit should be four.")
    assert pair["from"].endswith(".md") and pair["to"].startswith(PATH + ":")
    results = series.check_graph(project, Reviewer(), pair, automatic=True)
    assert "Limit should be four" in series.correction_prompt(project, series.feedback(results))
    assert all(p.startswith("src/") for p in work.files(project))
    assert b"relcheck-issue" not in work.git(project, "diff", "--cached")


@pytest.mark.parametrize("edited,changed", [(False, False), (True, False), (True, True)])
def test_driver_gates_judge_and_repair(project, monkeypatch, edited, changed):
    monkeypatch.setattr(series, "prepare", lambda arm: project)
    pilot = Mock()
    pilot.treehash.return_value = "unchanged"
    monkeypatch.setattr(series, "pilot", lambda: pilot)
    monkeypatch.setattr(series, "assess", lambda *a: {"private": "secret_grade"})
    monkeypatch.setattr(series, "Reviewer", lambda step: Reviewer())
    answers = [json.dumps(dict(edits=[EDIT], finish=True)) if edited else DONE]
    if edited:
        fix = dict(EDIT, old="required = True", new="required = bool(1)")
        answers.append(json.dumps(dict(edits=[fix])) if changed else DONE)
    monkeypatch.setattr(solve, "call", Mock(side_effect=answers))
    series.run("relcheck")
    score = model.read(project.parent / "1.score.json")
    assert bool(score["relation"]) == edited
    assert solve.call.call_count == 1 + int(edited)
    assert "secret_grade" not in str(solve.call.call_args_list)
    assert (project.parent / "1r.checks.json").exists() == changed
    assert (project.parent / "1.checks.json").exists() == edited
    assert solve.public.call_count == int(edited) + int(changed)


def test_meter_isolates_correction_and_counts_it_against_budget(project, monkeypatch):
    monkeypatch.setattr(model, "BASE", project.parent)
    commands, histories = [], []
    def invoke(cmd, **kwargs):
        commands.append(cmd)
        kwargs["stdout"].write('{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n')

    def meter(events, prior, judge):
        histories.append([r["thread"] for r in prior])
        delta = dict(input_tokens=10, output_tokens=2, cached_input_tokens=5, reasoning_output_tokens=1)
        return dict(thread=prior[0]["thread"] if prior else str(len(commands)), delta=delta)

    monkeypatch.setattr(model.subprocess, "run", invoke)
    monkeypatch.setattr(model, "_meter", meter)
    for kind in ("solve", "judge", "repair", "solve"):
        model.call("relcheck", 1, kind, "prompt", judge=kind == "judge")
    assert histories == [[], [], [], ["1"]]
    assert "resume" not in commands[2] and commands[3][-3:] == ["resume", "1", "-"]
    report = model.read(project.parent / "run/relcheck/costs-by-role.json")
    assert [report[k]["total_tokens"] for k in ("main", "repair", "judge", "total")] == [24, 12, 12, 48]
    model.write(model.CONF, dict(model.read(model.CONF), solver_uncached_stop=21))
    with pytest.raises(RuntimeError, match="budget stop"):
        model.call("relcheck", 2, "solve", "prompt")
    assert len(commands) == 4

def test_empty_step_accounting_does_not_double_count_duplicate_judges():
    gates = offline.audit()["gates"]
    assert gates["no_initial_change"] == [3, 6, 7, 8]
    assert gates["unchanged_after_repair"] == [7, 8]
    historical = gates["historical_calls_on_empty_steps"]
    assert historical["judge"]["calls"] == 8
    assert historical["repair"]["calls"] == 3
    assert historical["total"]["total_tokens"] == 322291
