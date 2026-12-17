"""Use synthetic task trees only. No Docker, external archive, or solver."""
import io
from hashlib import sha1, sha256
import json
from pathlib import Path
import sys
import tarfile
import zlib
import pytest

from evaluation.slop_code import checkpoint_audit, from_001, pilot, report


@pytest.fixture
def guided(tmp_path, monkeypatch):
    """Build a synthetic distribution. Keep historic scoring and solver files out."""
    monkeypatch.setattr(pilot, "BASE", tmp_path)
    path = tmp_path / "runs/database_migration_required_001/initial-treatment.tar"
    path.parent.mkdir(parents=True)
    with tarfile.open(path, "w") as archive:
        for name, data in {
            "relcheck/__main__.py": b"# old tool",
            from_001.SKILL: b"old instructions",
            from_001.METADATA: b"metadata",
            "evaluation/swe_milestone/adapter.py": b"HINT = 'old hint'",
            "evaluation/slop_code/pilot.py": b"REQUIRED = 'old workflow'",
            "evaluation/slop_code/grade.py": b"never include",
            "tests/fixture.py": b"never include",
            ".relcheck/graph.json": b"never include",
            "relcheck/../unrelated.py": b"never include",
        }.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    monkeypatch.setattr(from_001, "FROZEN_SHA256", sha256(path.read_bytes()).hexdigest())
    return path


def test_guided_001_preserves_old_cli_and_excludes_unrelated_files(guided):
    variant = pilot.guided_001()
    files = json.loads(variant.payload)
    assert set(files) == {"relcheck/__main__.py", from_001.METADATA, from_001.SKILL}
    assert files["relcheck/__main__.py"] == "# old tool"
    assert files[from_001.METADATA] == "metadata"
    text = files[from_001.SKILL] + pilot.treatment_hint(True, variant)
    assert "--watch" in text and "verify --edge" in text
    assert "check --review" not in text and "list --outline" not in text
    assert "$HOME" not in text and "never include" not in text
    guided.write_bytes(b"changed")
    with pytest.raises(ValueError, match="unexpected frozen"):
        pilot.guided_001()


def test_guided_001_is_selected_for_both_preflight_and_run(guided, tmp_path, monkeypatch):
    variant = pilot.guided_001()
    calls = []
    monkeypatch.setattr(pilot.os, "umask", lambda _: None)
    monkeypatch.setattr(pilot, "docker", lambda *args: b"synthetic")
    monkeypatch.setattr(pilot, "write_report", lambda _: None)
    monkeypatch.setattr(pilot, "adoption", lambda _: "used")

    def validate(problem, *, treatment):
        pilot.preflight(problem).mkdir(parents=True, exist_ok=True)
        calls.append(("validate", treatment))

    def run(root, arm, problem, required, *, treatment):
        assert required
        meta = json.loads((root / "manifest.json").read_bytes())
        assert meta["base_archive_sha256"] == from_001.FROZEN_SHA256
        assert meta["relcheck_sha256"] == sha256(variant.payload + variant.hint.encode()).hexdigest()
        assert meta["treatment_prompt_sha256"] == sha256(pilot.treatment_hint(True, variant).encode()).hexdigest()
        calls.append((arm, treatment))

    monkeypatch.setattr(pilot, "validate", validate)
    monkeypatch.setattr(pilot, "run_arm", run)
    argv = ["pilot", "--from-001", "--require-review", "--relcheck-only"]
    monkeypatch.setattr(sys, "argv", argv)
    pilot.main()
    assert not (tmp_path / "preflight/relcheck-only-required.json").exists()
    monkeypatch.setattr(sys, "argv", [*argv, "--run"])
    pilot.main()
    assert calls == [("validate", variant), ("relcheck", variant)]
    monkeypatch.setattr(from_001, "REQUIRED", "modified")
    with pytest.raises(RuntimeError, match="rerun preflight"):
        pilot.main()
    assert len(calls) == 2


def test_guided_install_only_for_treatment(guided, monkeypatch):
    installed = []

    def inside(container, *args, **kw):
        if pilot.adapter._INSTALL in args:
            installed.append(kw["input"])
        return pilot.CONFIG["agent"].encode() if args[0] == "codex" else b""

    monkeypatch.setattr(pilot, "inside", inside)
    variant = pilot.guided_001()
    for tool in [False, True]:
        pilot.setup_solver("test", None, tool, guided.parent / "database_migration", treatment=variant)
    assert installed == [variant.payload]


@pytest.mark.parametrize("required", [False, True])
def test_manifest_hashes_the_exact_treatment_hint(tmp_path, monkeypatch, required):
    import hashlib

    monkeypatch.setattr(pilot, "BASE", tmp_path)
    monkeypatch.setattr(pilot, "docker", lambda *args: b"synthetic-image")
    hint = pilot.treatment_hint(required)
    manifest = pilot.manifest(tmp_path / "file_backup", required)
    assert manifest["treatment_prompt_sha256"] == hashlib.sha256(hint.encode()).hexdigest()
    assert (pilot.REQUIRED in hint) == required
    assert "/root/" not in hint


def test_changed_only_audit_excludes_initial_read_but_requires_every_changed_blob(tmp_path):
    def event(second, changed):
        return json.dumps(dict(time=f"1970-01-01T00:00:0{second}+00:00", action="check",
                               exit_code=0, results=[dict(section_changed=changed)])) + "\n"

    events = tmp_path / "events.jsonl"
    events.write_text(event(1, False) + event(2, True) + event(4, True))
    with tarfile.open(tmp_path / "snapshot.tar", "w") as archive:
        def add(name, data, when):
            info = tarfile.TarInfo(name)
            info.size, info.mtime = len(data), when
            archive.addfile(info, io.BytesIO(data))

        for second in (2, 4):
            body = f"import sqlite3\ndef f(): return {second}\n".encode()
            blob = f"blob {len(body)}\0".encode() + body
            oid = sha1(blob).hexdigest()
            add(f"./.git/objects/{oid[:2]}/{oid[2:]}", zlib.compress(blob), second)
        add("./migration_tool.py", body, 4)
        add("./requirements.txt", b"", 4)
    with pytest.raises(ValueError, match="missing source"):
        checkpoint_audit.versions(tmp_path)
    saved = checkpoint_audit.versions(tmp_path, changed_only=True)
    assert len(saved) == 2 and saved[-1] == (oid, body)
    events.write_text(event(2, True) + event(3, True) + event(4, True))
    with pytest.raises(ValueError, match="missing source"):
        checkpoint_audit.versions(tmp_path, changed_only=True)
    assert checkpoint_audit.versions(tmp_path, endpoints=True) == saved
    events.write_text(event(2, False).replace('"check"', '"create"') + event(4, True))
    assert checkpoint_audit.versions(tmp_path, include_create=True) == saved

    # A 60 ms command ending at 03.020 includes 02, but a 10 ms one does not.
    first = dict(json.loads(event(3, True)), time="1970-01-01T00:00:03.020+00:00")

    def write_timed(duration):
        events.write_text(json.dumps(dict(first, elapsed_ms=duration)) + "\n" + event(4, True))

    write_timed(60)
    assert checkpoint_audit.versions(tmp_path) == saved
    write_timed(10)
    with pytest.raises(ValueError, match="missing source"):
        checkpoint_audit.versions(tmp_path)
    write_timed(-1)
    with pytest.raises(ValueError, match="duration"):
        checkpoint_audit.versions(tmp_path)
    events.write_text(event(2, True) + json.dumps(dict(first, elapsed_ms=60)) + "\n" + event(4, True))
    with pytest.raises(ValueError, match="separate"):
        checkpoint_audit.versions(tmp_path)
    events.write_text(event(2, True) + event(4, True))
    with tarfile.open(tmp_path / "snapshot.tar", "a") as archive:
        add("./migration_tool.py", b"# final edit\n", 5)
    with pytest.raises(ValueError, match="differs from submission"):
        checkpoint_audit.versions(tmp_path)
    assert checkpoint_audit.versions(tmp_path, include_submission=True) == [
        *saved, ("submission", b"# final edit\n")]


def test_treatment_only_keeps_preflight_and_control_separate(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "BASE", tmp_path)
    monkeypatch.setattr(pilot.os, "umask", lambda mask: None)
    monkeypatch.setattr(pilot, "manifest", lambda problem, required, **kwargs: {
        "problem": problem.name, "required_review": required, "order": ["relcheck", "baseline"]})
    monkeypatch.setattr(pilot, "validate", lambda p, **kwargs: pilot.preflight(p).mkdir(parents=True, exist_ok=True))
    calls = []
    monkeypatch.setattr(pilot, "run_arm", lambda root, arm, p, required=False, **kwargs:
                        calls.append((root.name, arm, required)))
    monkeypatch.setattr(pilot, "adoption", lambda root: "used")
    monkeypatch.setattr(pilot, "write_report", lambda root: None)

    def run(*flags):
        monkeypatch.setattr(sys, "argv", ["pilot", "--problem", "database_migration",
                                          "--require-review", *flags])
        pilot.main()

    run()
    run("--relcheck-only")
    assert not calls
    run("--relcheck-only", "--run")
    assert calls == [("database_migration_relcheck_required_001", "relcheck", True)]
    with pytest.raises(RuntimeError, match="do not mix trial settings"):
        run("--run", "--name", calls[0][0])
    run("--run")
    assert calls[1:] == [("database_migration_required_001", "relcheck", True),
                         ("database_migration_required_001", "baseline", False)]


@pytest.mark.parametrize("task,entry,steps", [
    ("file_backup", "backup_scheduler.py", 4),
    ("database_migration", "migration_tool.py", 5),
])
def test_same_current_task_for_both_arms(tmp_path, monkeypatch, task, entry, steps):
    monkeypatch.setattr(pilot, "BASE", tmp_path)
    template = tmp_path / "runner/configs/prompts/just-solve.jinja"
    template.parent.mkdir(parents=True)
    template.write_text("Solve\n{% if not is_continuation %}\nfirst\n{% else %}\nlater\n"
                        "{% endif %}\n{{ spec.strip() }}\n")
    problem = tmp_path / "problems" / task
    problem.mkdir(parents=True)
    assert steps == pilot.STEPS[task] == report.CHECKPOINTS[task]
    for i in range(1, steps + 1):
        (problem / f"checkpoint_{i}.md").write_text(
            f"task-{i} %%%ENTRYPOINT:entry_command%%% %%%ENTRYPOINT:entry_file%%%")
    (problem / "tests").mkdir()
    (problem / "tests/hidden.py").write_text("do not transfer")
    for i in range(1, steps + 1):
        base = pilot.prompt(i, False, problem)
        guidance = pilot.treatment_hint()
        assert f"{pilot.HOME}/.relcheck-tool/bin/relcheck" in guidance
        assert "$HOME" not in guidance
        assert pilot.prompt(i, True, problem) == base + guidance.encode()
        assert pilot.prompt(i, False, problem, required=True) == base
        assert pilot.prompt(i, True, problem, required=True) == (
            base + (guidance + pilot.REQUIRED).encode())
        variant = pilot.Treatment(b"prior", "prior guidance", "additional requirement")
        assert pilot.prompt(i, False, problem, True, treatment=variant) == base
        assert pilot.prompt(i, True, problem, True, treatment=variant) == (
            base + b"prior guidanceadditional requirement")
        assert base.count(b"task-") == 1 and b"do not transfer" not in base
        assert f"task-{i} python {entry} {entry}".encode() in base
        assert (b"first" if i == 1 else b"later") in base
        assert b"relcheck" not in base.lower()


def test_no_workspace_assets_for_database(monkeypatch, tmp_path):
    calls = []
    def inside(container, *args, **kwargs):
        calls.append(args)
        return pilot.CONFIG["agent"].encode() if args[0] == "codex" else b""

    monkeypatch.setattr(pilot, "inside", inside)
    monkeypatch.setattr(pilot, "add_files", lambda *args: pytest.fail("unexpected starter files"))
    problem = tmp_path / "database_migration"
    pilot.setup_solver("isolated", None, False, problem)
    assert ("git", "init", "-q") in calls
    assert all(pilot.adapter._INSTALL not in args for args in calls)
    assert pilot.preflight(problem) != pilot.preflight(Path("file_backup"))


def test_review_gate_requires_a_saved_relation_and_actual_result(tmp_path):
    graph = dict(sections=[dict(id="s1", file="a.py"), dict(id="s2", file="a.py")],
                 edges=[{"from": "s1", "to": "s2", "id": "e1",
                         "check": dict(type="review", spec="Why keep the alternate path?")}])
    with tarfile.open(tmp_path / "snapshot.tar", "w") as archive:
        for name, body in [("./.relcheck/graph.json", json.dumps(graph).encode()),
                           ("./a.py", b"value = 1\n")]:
            info = tarfile.TarInfo(name)
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))

    def evidence(*events):
        (tmp_path / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
        return pilot.review_evidence(tmp_path)

    empty = dict(action="check", mode="worktree", exit_code=0, results=[])
    review = dict(id="graph:e1", status="warn", review=True)
    explicit = dict(empty, action="verify", results=[review])
    assert evidence(empty) is None
    assert evidence(explicit, empty) is None
    assert evidence(empty, dict(explicit, exit_code=2)) is None
    assert evidence(empty, dict(explicit, results=[dict(review, id="graph:e2")])) is None
    assert evidence(empty, dict(explicit, results=[dict(review, review=False)])) is None
    assert evidence(empty, explicit) == dict(changed=0, requested=1, distinct=1)
    changed = dict(empty, results=[dict(review, section_changed=True)])
    assert evidence(changed, explicit) == dict(changed=1, requested=1, distinct=1)
    # A named review returned from check counts once, without a second verify.
    assert evidence(dict(empty, results=[dict(review, section_changed=False)])) == dict(
        changed=0, requested=1, distinct=1)
