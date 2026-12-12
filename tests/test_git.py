import subprocess

import pytest

from relcheck import git
from relcheck.model import Hunk


def _git(root, *a):
    subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t")
    _git(tmp_path, "config", "user.name", "t")
    return tmp_path


def _commit(repo, msg="c"):
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)


def test_parse_hunks():
    text = ("diff --git a/x b/x\n@@ -10,2 +10,5 @@\n-a\n+b\n@@ -20 +23 @@\n-c\n+d\n"
            "@@ -30,0 +31,3 @@ def f():\n+x\n@@ -40,2 +40,0 @@\n")
    assert git.parse_hunks(text) == [Hunk(10, 2, 10, 5), Hunk(20, 1, 23, 1),
                                     Hunk(30, 0, 31, 3), Hunk(40, 2, 40, 0)]


def test_repo_root(repo):
    (repo / "sub").mkdir()
    assert git.repo_root(repo / "sub").resolve() == repo.resolve()


def test_blob_roundtrip(repo):
    (repo / "a.txt").write_text("hello\n")
    h = git.hash_object(repo, "a.txt")
    assert git.blob_exists(repo, h)
    assert git.read_blob(repo, h) == b"hello\n"
    assert not git.blob_exists(repo, "0" * 40)


def test_hash_without_write(repo):
    (repo / "a.txt").write_text("zzz\n")
    h = git.hash_object(repo, "a.txt", write=False)
    assert not git.blob_exists(repo, h)


def test_diff_file_against_baseline(repo):
    (repo / "a.txt").write_text("1\n2\n3\n4\n5\n")
    base = git.hash_object(repo, "a.txt")
    (repo / "a.txt").write_text("1\nTWO\n3\n3b\n4\n")  # edit line 2, insert after 3, drop 5
    d = git.diff_file(repo, "a.txt", base)
    assert d.path == "a.txt" and not d.binary_changed
    assert d.hunks == [Hunk(2, 1, 2, 1), Hunk(3, 0, 4, 1), Hunk(5, 1, 5, 0)]


def test_diff_insert_semantics(repo):
    (repo / "a.txt").write_text("1\n2\n")
    base = git.hash_object(repo, "a.txt")
    (repo / "a.txt").write_text("1\nnew\n2\n")
    assert git.diff_file(repo, "a.txt", base).hunks == [Hunk(1, 0, 2, 1)]


def test_diff_unchanged_and_missing(repo):
    (repo / "a.txt").write_text("1\n")
    base = git.hash_object(repo, "a.txt")
    assert git.diff_file(repo, "a.txt", base).hunks == []
    (repo / "a.txt").unlink()
    d = git.diff_file(repo, "a.txt", base)
    assert d.hunks == [Hunk(1, 1, 0, 0)]


def test_diff_new_file(repo):
    (repo / "a.txt").write_text("1\n2\n")
    assert git.diff_file(repo, "a.txt", None).hunks == [Hunk(0, 0, 1, 2)]


def test_diff_binary(repo):
    (repo / "b.bin").write_bytes(b"\x00\x01\x02")
    base = git.hash_object(repo, "b.bin")
    assert git.diff_file(repo, "b.bin", base) == git.FileDiff("b.bin")
    (repo / "b.bin").write_bytes(b"\x00\x01\x03")
    d = git.diff_file(repo, "b.bin", base)
    assert d.binary_changed and d.hunks == []


def test_head_blob_and_diff_head(repo):
    (repo / "a.txt").write_text("1\n2\n")
    assert git.head_blob(repo, "a.txt") is None  # no commits yet
    _commit(repo)
    assert git.head_blob(repo, "a.txt") is not None
    assert git.head_blob(repo, "nope.txt") is None
    (repo / "a.txt").write_text("1\n2\n3\n")
    assert git.diff_head(repo, "a.txt").hunks == [Hunk(2, 0, 3, 1)]


def test_changed_files(repo):
    (repo / "a.txt").write_text("1\n")
    (repo / "b.txt").write_text("1\n")
    _commit(repo)
    (repo / "a.txt").write_text("2\n")
    (repo / "c.txt").write_text("new\n")
    assert git.changed_files(repo) == ["a.txt", "c.txt"]
    _git(repo, "add", "a.txt")
    assert git.changed_files(repo, staged=True) == ["a.txt"]


def test_git_error(tmp_path):
    with pytest.raises(git.GitError):
        git.repo_root(tmp_path)
