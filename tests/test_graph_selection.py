"""Selection for unified verify, and staged changes to graph definitions."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from relcheck.engine import Engine, EngineError
from relcheck.model import EdgeState, Status


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)


@pytest.fixture
def engine(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "agent@example.org")
    git(tmp_path, "config", "user.name", "Agent")
    git(tmp_path, "config", "core.hooksPath", ".disabled-for-fixture")
    for name in ("a.txt", "b.txt", "c.txt"):
        (tmp_path / name).write_text("one\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "original")
    eng = Engine(tmp_path)
    eng.init(discover=False)
    return eng


def test_selected_does_not_drop_other_dirty_edges(engine):
    a = engine.link("a.txt", "b.txt", "docs", "static")
    b = engine.link("b.txt", "c.txt", "docs", "static")
    assert not engine.check().results
    (engine.root / "c.txt").write_text("two\n")
    with pytest.raises(EngineError, match="no edge unknown"):
        engine.check(select={"unknown"})
    run = engine.check(select={a.id})
    assert [r.edge_id for r in run.results] == [a.id]
    assert run.graph.edges[1].state is EdgeState.STALE
    assert [r.edge_id for r in engine.check().results] == [b.id]
    assert not engine.check().results
    assert [r.edge_id for r in engine.check(force=True).results] == [a.id, b.id]


def test_edit_in_place_validates_both_ends_and_spec_before_saving(engine):
    e = engine.link("a.txt", "b.txt", "docs", "static")
    before = engine.store.graph_path.read_bytes()
    for edit in ({"spec": ""}, {"spec": "unsupported"}, {"spec": "exists:"},
                 {"frm": "b.txt"}, {"frm": "c.txt", "to": "c.txt", "spec": "exists:bad"}):
        with pytest.raises(EngineError):
            engine.relink(e.id, **edit)
        assert engine.store.graph_path.read_bytes() == before
    updated = engine.relink(e.id, spec="exists:missing.txt")
    assert (updated.id, updated.state) == (e.id, EdgeState.STALE)
    assert engine.check().exit_code == 1
    engine.relink(e.id, frm="c.txt", spec="exists")
    assert [r.status for r in engine.check().results] == [Status.PASS]


def test_staged_rechecks_a_new_and_an_amended_edge_after_local_verification(engine):
    e = engine.link("a.txt", "b.txt", "docs", "static")
    git(engine.root, "add", ".")
    run = engine.check_staged()
    assert [r.edge_id for r in run.results] == [e.id]
    git(engine.root, "commit", "-qm", "relationship")
    assert not engine.check_staged().results
    engine.relink(e.id, spec="exists:c.txt")
    assert engine.check().exit_code == 0  # no longer STALE
    git(engine.root, "add", ".")
    result, = engine.check_staged().results
    assert result.check == "exists:c.txt"
    git(engine.root, "commit", "-qm", "change check")
    engine.relink(e.id, to="c.txt")
    assert engine.check().exit_code == 0
    git(engine.root, "add", ".")
    assert [r.edge_id for r in engine.check_staged().results] == [e.id]


@pytest.mark.parametrize("prefix", ["", f"{Path(sys.executable).name} -B "])
def test_only_staged_script_edits_trigger_their_edge(engine, prefix, monkeypatch):
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    script = engine.root / ".relcheck/checks/run.py"
    script.write_text("raise SystemExit(0)\n")
    e = engine.link("a.txt", "b.txt", "contract", "executable",
                    prefix + ".relcheck/checks/run.py")
    with pytest.raises(EngineError, match="does not exist"):
        engine.relink(e.id, spec=prefix + "missing.py")
    engine.link("b.txt", "c.txt", "docs", "static")
    git(engine.root, "add", ".")
    git(engine.root, "commit", "-qm", "relationships")
    script.write_text("raise SystemExit(1)\n")
    assert not engine.check_staged().results
    git(engine.root, "add", ".")
    script.write_text("raise SystemExit(0)\n")
    result, = engine.check_staged().results
    assert (result.edge_id, result.status) == (e.id, Status.FAIL)
    git(engine.root, "rm", "--cached", "-f", ".relcheck/checks/run.py")
    result, = engine.check_staged().results
    assert (result.edge_id, result.status) == (e.id, Status.ERROR)
