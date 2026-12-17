"""Keep graph scans content-based without one Git process per unchanged view."""
import os
import shutil
import subprocess

import pytest

from relcheck import git
from relcheck.engine import Engine
from relcheck.model import Status


def test_empty_scan_batches_and_same_stat_edit_still_fires(tmp_path, monkeypatch):
    git._run(tmp_path, ["init", "-q"])
    for i in range(32):
        (tmp_path / f"f{i}.go").write_bytes(f"const N = {i}\n".encode())
    engine = Engine(tmp_path)
    engine.init(discover=False)
    edge = engine.link("f0.go", "f1.go", "contract", "static")

    commands = []
    run = git._run

    def record(root, args, *rest, **kwargs):
        commands.append(args)
        return run(root, args, *rest, **kwargs)

    monkeypatch.setattr(git, "_run", record)
    assert engine.check().results == []
    assert sum(args[0] == "cat-file" for args in commands) == 1
    assert not any(args[0] == "hash-object" for args in commands)

    commands.clear()
    changed = tmp_path / "f0.go"
    before = changed.stat()
    changed.write_bytes(b"const N = 9\n")
    os.utime(changed, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert [r.edge_id for r in engine.check().results] == [edge.id]
    assert sum(args[0] == "hash-object" for args in commands) == 1
    assert engine.check().results == []

    changed.unlink()
    (tmp_path / "new.go").write_bytes(b"package app\n")
    assert engine.check().results[0].status is Status.NEEDS_HUMAN
    index = engine.store.load_index()
    assert not index.get("f0.go").baselines
    assert git.read_blob(tmp_path, index.get("new.go").baselines["new.go"]) == b"package app\n"


def test_many_unrelated_edits_bound_git_work_without_losing_late_watch(tmp_path, monkeypatch):
    git._run(tmp_path, ["init", "-q"])
    paths = [tmp_path / f"f{i}.go" for i in range(10)]
    for path in paths:
        path.write_text("const N = 0\n")
    engine = Engine(tmp_path)
    engine.init(discover=False, use_llm=False)
    edge = engine.link("f7.go", "f8.go", "contract", "executable", "python3 -c pass", watch=["f9.go"])
    for path in paths[:7]:
        path.write_text("const N = 1\n")
    commands = []
    original = git._run

    def record(root, args, *rest, **kwargs):
        commands.append(args)
        return original(root, args, *rest, **kwargs)

    monkeypatch.setattr(git, "_run", record)
    report = engine.check().agent_text()
    assert "f0.go:1, f1.go:1, f2.go:1, +4 more" in report
    assert sum(cmd[0] == "diff" for cmd in commands) == 3
    assert not any(cmd[:2] == ["cat-file", "blob"] for cmd in commands)
    assert "f0.go" not in engine.check().agent_text()
    for path in paths[:7] + [paths[-1]]:
        path.write_text("const N = 2\n")
    run = engine.check()
    assert [(r.edge_id, r.status) for r in run.results] == [(edge.id, Status.PASS)]
    assert run.section_triggers == {edge.id}
    engine.link("f5.go", "f6.go", "contract", "static")
    assert not engine.check().results


def test_normalization_is_independent_of_filenames_and_clean_filters(tmp_path):
    git._run(tmp_path, ["init", "-q"])
    git._run(tmp_path, ["config", "filter.broken.clean", "false"])
    git._run(tmp_path, ["config", "filter.broken.required", "true"])
    (tmp_path / ".gitattributes").write_bytes(b"*.txt filter=broken\n")
    files = {
        "- spaced 中文.txt": (b"x\r\ny\r", b"x\ny\n"),
        "empty.txt": (b"", b""),
        "image.bin": (b"\0\r\n", b"\0\r\n"),
        "raw.txt": (b"\xff\r\n", b"\xff\r\n"),
    }
    if os.name != "nt":
        files['"line\nbreak.txt'] = (b"other\r\n", b"other\n")
    for path, (raw, _) in files.items():
        (tmp_path / path).write_bytes(raw)
    engine = Engine(tmp_path)
    index, _, _ = engine.init(discover=False)
    for path, (_, expected) in files.items():
        assert git.read_blob(tmp_path, index.get(path).baselines[path]) == expected
    engine.link("- spaced 中文.txt", "image.bin", "contract", "static")
    (tmp_path / "- spaced 中文.txt").write_bytes(b"x\ny\n")
    assert not engine.check().results
    (tmp_path / "- spaced 中文.txt").write_bytes(b"x\nz\r\n")
    assert engine.check().results[0].status is Status.PASS


def test_missing_baseline_object_is_restored_in_fresh_repo(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    for repo in (first, second):
        repo.mkdir()
        git._run(repo, ["init", "-q"])
        (repo / "local.txt").write_bytes(b"local content\n")
    index, _, _ = Engine(first).init(discover=False)
    oid = index.get("local.txt").baselines["local.txt"]
    shutil.copytree(first / ".relcheck", second / ".relcheck")
    assert not git.blob_exists(second, oid)
    assert Engine(second).check().results == []
    assert git.read_blob(second, oid) == b"local content\n"


@pytest.mark.parametrize("algorithm", ["sha1", "sha256"])
def test_blob_comparison_uses_the_repository_object_format(tmp_path, algorithm):
    init = subprocess.run(["git", "init", "-q", f"--object-format={algorithm}"],
                          cwd=tmp_path, capture_output=True)
    if init.returncode:
        pytest.skip("installed Git does not support the requested object format")
    content = "小节\n".encode()
    oid = git.hash_bytes(tmp_path, content)
    assert git.existing_blobs(tmp_path, [oid, oid, "0" * len(oid), "HEAD\n"]) == {oid}
    assert git.matches_blob(content, oid)
    assert not git.matches_blob(content + b"\n", oid)
