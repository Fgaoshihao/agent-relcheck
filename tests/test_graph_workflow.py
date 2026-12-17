"""Offline registration, incremental checks and repair across successive edits."""
import json

import pytest

from relcheck import catalog, git
from relcheck.cli import main
from relcheck.engine import Engine, EngineError
from relcheck.model import EdgeState, Status


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git._run(tmp_path, ["init", "-q"])
    git._run(tmp_path, ["config", "core.hooksPath", ".no-hooks"])
    (tmp_path / "price.proto").write_text("message Price {\n  string currency = 1;\n}\n")
    (tmp_path / "reader.py").write_text("def currency(row):\n    return row.get('currency')\n")
    (tmp_path / "service.go").write_text("package service\n\n// public\nconst Mode = 1\n\n// private\nconst Debug = 0\n")
    git._run(tmp_path, ["add", "."])
    git._run(tmp_path, ["-c", "user.name=Test", "-c", "user.email=test@example.org",
                        "commit", "-qm", "start"])
    engine = Engine(tmp_path)
    engine.init(discover=False, use_llm=False)
    return engine


def test_local_contract_reports_later_drift_and_rechecks_repair(repo, capsys, monkeypatch):
    log = repo.root.parent / "events.jsonl"
    monkeypatch.setenv("RELCHECK_EVENTS", str(log))
    script = ".relcheck/checks/price.py"
    (repo.root / script).write_text(
        "import json, runpy\n"
        "from pathlib import Path\n"
        "field = Path('price.proto').read_text().splitlines()[1].split()[1]\n"
        "actual = runpy.run_path('reader.py')['currency']({field: 'EUR'})\n"
        "print(json.dumps({'expected': 'EUR', 'actual': str(actual)}))\n"
        "raise SystemExit(int(actual != 'EUR'))\n")
    assert main(["create", "price.proto:2", "reader.py::currency", script, "--type", "executable"]) == 0
    assert main(["check"]) == 0
    assert "PASS graph:e1" in capsys.readouterr().out
    assert main(["check", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []

    (repo.root / "price.proto").write_text("message Price {\n  string currency_code = 1;\n}\n")
    assert main(["check"]) == 1
    output = capsys.readouterr().out
    assert "price.proto:2 -> reader.py:1-2" in output
    assert "expected: EUR" in output and "actual:   None" in output
    assert main(["check"]) == 1  # unresolved failure still blocks without new edits
    (repo.root / "reader.py").write_text("def currency(row):\n    return row.get('currency_code')\n")
    assert main(["check"]) == 0
    assert repo.check().results == []
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert [r["status"] for row in rows for r in row.get("results", [])] == ["pass", "fail", "fail", "pass"]
    assert [r["section_changed"] for row in rows for r in row.get("results", [])] == [False, True, False, True]
    assert all(row["mode"] == "worktree" for row in rows if row["action"] == "check")
    assert "price.proto" not in log.read_text() and "EUR" not in log.read_text()


def test_multiple_new_relations_run_once_and_only_changed_relation_repeats(repo):
    first = catalog.create("price.proto:2", "reader.py::currency", "exists", check_type="static")
    (repo.root / "other.go").write_text("const ClientMode = 1\n")
    second = catalog.create("service.go:4", "other.go:1", "exists", check_type="static")
    assert [r["id"] for r in catalog.list_relations() if r["state"] == "stale"] == [first, second]
    assert ["graph:" + r.edge_id for r in repo.check().results] == [first, second]
    assert not repo.check().results
    (repo.root / "other.go").write_text("const ClientMode = 2\n")
    assert ["graph:" + r.edge_id for r in repo.check().results] == [second]
    (repo.root / "client.proto").write_text("message New {}\n")
    catalog.update(second, target="client.proto:1")
    assert ["graph:" + r.edge_id for r in repo.check().results] == [second]
    assert not repo.check().results


def test_empty_scan_reports_only_bounded_locations_and_no_automatic_links(repo, capsys, monkeypatch):
    log = repo.root.parent / "calls.jsonl"
    monkeypatch.setenv("RELCHECK_EVENTS", str(log))
    assert "No graph relationships" in repo.check().agent_text()
    repo.link("service.go:4", "reader.py:2", "contract", "static")
    source = repo.root / "service.go"
    source.write_text(source.read_text().replace("Debug = 0", "Debug = 1"))
    for n in range(5):
        (repo.root / f"new{n}.go").write_text("private source content\n")
    assert main(["check"]) == 0
    text = capsys.readouterr().out
    assert "No graph checks ran" in text and "passed" not in text
    assert "relcheck create" not in text
    assert "service.go:7" in text and "new0.go (new)" in text and "+3 more" in text
    assert "private source content" not in text and "new4.go" not in text
    assert "service.go" not in log.read_text()
    assert len(catalog.list_relations()) == 1
    no_change = repo.check().agent_text()
    assert "No graph checks ran" in no_change and "service.go" not in no_change
    assert "relcheck create" not in no_change
    source.write_text(source.read_text().replace("Debug = 1", "Debug = 2"))
    assert main(["check", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []


@pytest.mark.parametrize("path,reason", [("bad.unsupported", "unsupported"), ("ignored.go", "ignored"),
                                         (".relcheck/checks/foo.py", "internal")])
def test_registration_failure_keeps_graph_and_index_unchanged(repo, path, reason):
    (repo.root / ".gitignore").write_text("ignored.go\n")
    (repo.root / path).write_text("contents\n")
    (repo.root / "first.proto").write_text("message Test {}\n")
    before = repo.store.index_path.read_bytes()
    with pytest.raises(EngineError, match=reason) as err:
        catalog.create("first.proto", path, "exists", check_type="static")
    assert "relcheck init" not in str(err.value)
    assert repo.store.index_path.read_bytes() == before
    assert catalog.list_relations() == []


def test_new_registration_uses_current_lines_and_preserves_older_pending_changes(repo):
    old = repo.link("service.go:4", "reader.py:2", "contract", "static", "exists:missing.txt")
    source = repo.root / "service.go"
    source.write_text("// header\n" + source.read_text().replace("Mode = 1", "Mode = 2"))
    new = catalog.create("service.go:8", "price.proto:2", "exists", check_type="static")
    run = repo.check(select={new.split(":")[1]})
    assert [r.status for r in run.results] == [Status.PASS]
    assert [row["source"] for row in catalog.list_relations()] == ["service.go:5-5", "service.go:8-8"]
    assert run.graph.edges[0].state is EdgeState.STALE
    assert all(s.anchor_blob is None for s in run.graph.sections)
    assert "anchor_blob" not in repo.store.graph_path.read_text()
    result, = repo.check().results
    assert (result.edge_id, result.status) == (old.id, Status.FAIL)


@pytest.mark.parametrize("mode", ["worktree", "staged", "verified-staged", "verified-local"])
def test_only_shifts_after_registration_are_applied(repo, mode):
    source = repo.root / "service.go"
    source.write_text("// before\n" + source.read_text())
    catalog.create("service.go:5", "price.proto:2", "exists", check_type="static")
    if mode.startswith("verified"):
        assert len(repo.check().results) == 1
    source.write_text("// after\n" + source.read_text())
    if mode != "worktree":
        git._run(repo.root, ["add", "service.go" if mode == "verified-local" else "."])
        source.write_text("// local only\n" + source.read_text())
    run = repo.check_staged() if mode != "worktree" else repo.check()
    assert [r.status for r in run.results] == [Status.PASS]
    assert run.graph.section(run.graph.edges[0].from_).lines == (6, 6)


def test_changed_local_verifier_reruns_all_users_without_advancing_other_checks(repo):
    script = repo.root / ".relcheck/checks/rule.py"
    script.write_text("raise SystemExit(0)\n")
    spec = script.relative_to(repo.root).as_posix()
    a = catalog.create("price.proto:2", "reader.py::currency", spec, check_type="executable")
    b = catalog.create("service.go:4", "reader.py::currency", "python3 " + spec, check_type="executable")
    catalog.create("service.go:7", "reader.py:1", "exists", check_type="static")
    assert len(repo.check().results) == 3
    assert not repo.check().results
    script.write_text("raise SystemExit(1)\n")
    selected, = repo.check(select={a.split(":")[1]}).results
    assert selected.status is Status.FAIL
    assert [(f"graph:{r.edge_id}", r.status) for r in repo.check().results] == [(a, Status.FAIL), (b, Status.FAIL)]
    script.write_text("raise SystemExit(0)\n")
    assert [r.status for r in repo.check().results] == [Status.PASS, Status.PASS]
    assert not repo.check().results
    script.unlink()
    assert len(repo.check().results) == 2
    assert "raise SystemExit" not in repo.store.index_path.read_text()


def test_empty_selection_blocks_until_a_real_test_runs(repo, capsys):
    catalog.create("service.go:4", "price.proto:2", "python3 -m unittest discover -s . -p check_*.py",
                   check_type="executable")
    assert main(["check"]) == 2
    text = capsys.readouterr().out
    assert "No tests ran" in text and "passed" not in text
    assert main(["check"]) == 2
    (repo.root / "check_sample.py").write_text(
        "import unittest\nclass Checks(unittest.TestCase):\n    def test_one(self): self.assertTrue(True)\n")
    assert main(["check"]) == 0
    assert not repo.check().results


def test_executable_watch_lifecycle_and_deletion(repo, capsys):
    (repo.root / "validate.py").write_text(
        "from pathlib import Path\nraise SystemExit(int('Mode = 2' in Path('service.go').read_text()))\n")
    assert main(["create", "price.proto:2", "reader.py::currency", "validate.py", "--type", "executable",
                 "--watch", "service.go:4", "--watch", "service.go:4"]) == 0
    assert main(["check"]) == 0
    assert main(["update", "graph:e1", "--check", "validate.py"]) == 0
    capsys.readouterr()
    assert main(["verify", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["watch"] == ["service.go:4-4"]
    source = repo.root / "service.go"
    source.write_text(source.read_text().replace("Debug = 0", "Debug = 1"))
    assert not repo.check().results
    source.write_text(source.read_text().replace("Mode = 1", "Mode = 2"))
    assert [r.status for r in repo.check().results] == [Status.FAIL]
    source.write_text(source.read_text().replace("Mode = 2", "Mode = 1"))
    assert [r.status for r in repo.check().results] == [Status.PASS]
    before = repo.store.graph_path.read_bytes()
    with pytest.raises(EngineError):
        catalog.update("graph:e1", watch=["missing.go:1"])
    assert repo.store.graph_path.read_bytes() == before
    assert main(["update", "graph:e1", "--watch", "service.go:7"]) == 0
    assert len(repo.check().results) == 1
    source.unlink()
    result, = repo.check().results
    assert result.status is Status.NEEDS_HUMAN
    assert "--watch" in result.evidence["resolve"][0]
    assert main(["update", "graph:e1", "--clear-watch"]) == 0
    assert catalog.list_relations()[0]["watch"] == []
    assert len(repo.store.load_graph().sections) == 2


def test_shared_watch_keeps_original_section_and_staged_selection(repo):
    (repo.root / "rule.py").write_text("raise SystemExit(0)\n")
    first = catalog.create("price.proto:2", "reader.py::currency", "rule.py",
                           check_type="executable", watch=["service.go:4"])
    second = catalog.create("service.go:4", "service.go:7", "exists", check_type="static")
    catalog.update(second, source="reader.py:1")
    assert catalog.list_relations()[0]["watch"] == ["service.go:4-4"]
    catalog.delete(second)
    assert len(repo.check().results) == 1
    git._run(repo.root, ["add", "."])
    git._run(repo.root, ["-c", "user.name=Test", "-c", "user.email=test@example.org",
                         "commit", "-qm", "contracts"])
    source = repo.root / "service.go"
    original = source.read_text()
    source.write_text(original.replace("Mode = 1", "Mode = 2"))
    assert not repo.check_staged().results
    git._run(repo.root, ["add", "service.go"])
    source.write_text(original)
    assert ["graph:" + row.edge_id for row in repo.check_staged().results] == [first]
    catalog.delete(first)
    assert not repo.store.load_graph().sections


@pytest.mark.parametrize("versioned", [True, False])
def test_focused_unittest_tracks_only_named_methods_and_staged_input(repo, versioned):
    suite = repo.root / "test_local.py"
    original = ("import unittest\nclass Local(unittest.TestCase):\n"
                "    def test_a(self): self.assertTrue(True)\n"
                "    def test_b(self): self.assertTrue(True)\n"
                "    def test_c(self): self.assertTrue(True)\n")
    suite.write_text(original)
    catalog.create("service.go:4", "reader.py:1", "python3 -m unittest test_local.Local.test_a test_local.Local.test_b",
                   check_type="executable")
    assert [r.status for r in repo.check().results] == [Status.PASS]
    git._run(repo.root, ["add", "." if versioned else "test_local.py"])
    git._run(repo.root, ["-c", "user.name=Test", "-c", "user.email=test@example.org",
                         "commit", "-qm", "suite"])
    suite.write_text(original.replace("test_c(self): self.assertTrue(True)", "test_c(self): self.fail()"))
    assert not repo.check().results
    suite.write_text(original.replace("test_b(self): self.assertTrue(True)", "test_b(self): self.fail()"))
    assert not repo.check_staged().results
    assert [r.status for r in repo.check().results] == [Status.FAIL]
    git._run(repo.root, ["add", "test_local.py"])
    suite.write_text(original)
    assert [r.status for r in repo.check_staged().results] == [Status.FAIL]
    assert [r.status for r in repo.check().results] == [Status.PASS]
    assert not repo.check().results
    suite.unlink()
    assert repo.check().exit_code != 0
