"""All git access for relcheck (WP1): blobs, `git diff -U0`, hunk parsing.

git is only ever called from this module, via `subprocess`. Paths are repo-relative
with forward slashes; `root` is the repository (working tree) root.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import subprocess
import tarfile
from pathlib import Path
from typing import Iterable, Optional, Union

from .model import FileDiff, Hunk

PathLike = Union[str, Path]


class GitError(Exception):
    """A git command failed."""


def _run(root: PathLike, args: list[str], input: Optional[bytes] = None,
         ok: tuple[int, ...] = (0,), *, local_only: bool = False) -> bytes:
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1"} if local_only else None
    try:
        p = subprocess.run(["git", *args], cwd=str(root), input=input, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError as e:
        raise GitError("git executable not found") from e
    if p.returncode not in ok:
        raise GitError(f"git {' '.join(args)} failed: {p.stderr.decode('utf-8', 'replace').strip()}")
    return p.stdout


def repo_root(start: PathLike = ".") -> Path:
    """Top-level directory of the repository containing `start`."""
    out = _run(start, ["rev-parse", "--show-toplevel"])
    return Path(out.decode("utf-8").strip())


def metadata_dir(root: PathLike) -> Path:
    """Git's local, worktree-specific directory, including linked worktrees."""
    return Path(_run(root, ["rev-parse", "--absolute-git-dir"]).decode().rstrip("\n"))


def hash_object(root: PathLike, path: PathLike, write: bool = True) -> str:
    """Blob hash of a file's current content; stored in the git object db if `write`."""
    args = ["hash-object"] + (["-w"] if write else []) + ["--", str(path)]
    return _run(root, args).decode().strip()


def hash_bytes(root: PathLike, data: bytes, write: bool = True) -> str:
    args = ["hash-object", "--stdin"] + (["-w"] if write else [])
    return _run(root, args, input=data).decode().strip()


def existing_blobs(root: PathLike, blobs: Iterable[str]) -> set[str]:
    """Check full object IDs in one Git process, without reading their contents."""
    ids = {oid for oid in blobs if re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", oid)}
    if not ids:
        return set()
    out = _run(root, ["cat-file", "--batch-check=%(objectname) %(objecttype)", "--buffer"],
               input=("\n".join(ids) + "\n").encode("ascii"), local_only=True)
    return {line.split()[0] for line in out.decode("ascii").splitlines() if line.endswith(" blob")}


def matches_blob(data: bytes, oid: str) -> bool:
    """Compare the same unfiltered bytes sent to hash-object --stdin."""
    digest = hashlib.new("sha1" if len(oid) == 40 else "sha256", usedforsecurity=False)
    digest.update(f"blob {len(data)}\0".encode("ascii"))
    digest.update(data)
    return digest.hexdigest() == oid


def read_blob(root: PathLike, blob: str) -> bytes:
    return _run(root, ["cat-file", "blob", blob])


def blob_exists(root: PathLike, blob: str) -> bool:
    try:
        _run(root, ["cat-file", "-e", f"{blob}^{{blob}}"])
        return True
    except GitError:
        return False


def head_blob(root: PathLike, path: str) -> Optional[str]:
    """Blob hash of `path` at HEAD, or None if it is not in the last commit
    (or there is no commit yet)."""
    try:
        out = _run(root, ["rev-parse", "--verify", "-q", f"HEAD:{path}"])
    except GitError:
        return None
    return out.decode().strip() or None


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_hunks(diff_text: str) -> list[Hunk]:
    """Parse `git diff -U0` output. A missing count means 1; numbers kept as printed."""
    hunks = []
    for line in diff_text.splitlines():
        m = _HUNK_RE.match(line)
        if m:
            os_, oc, ns, nc = m.groups()
            hunks.append(Hunk(int(os_), 1 if oc is None else int(oc),
                              int(ns), 1 if nc is None else int(nc)))
    return hunks


def diff_blobs(root: PathLike, old: Optional[str], new: Optional[str], path: str = "") -> FileDiff:
    """FileDiff between two blobs. `old`/`new` of None means an empty file
    (file added/removed). Binary content yields no hunks and `binary_changed`."""
    if old == new:
        return FileDiff(path)
    if not old or not new:
        empty = hash_bytes(root, b"")
        old = old or empty
        new = new or empty
        if old == new:
            return FileDiff(path)
    out = _run(root, ["diff", "-U0", "--no-color", "--no-ext-diff", old, new])
    text = out.decode("utf-8", "replace")
    if re.search(r"^Binary files .* differ$", text, re.M):
        return FileDiff(path, [], True)
    return FileDiff(path, parse_hunks(text), False)


def diff_file(root: PathLike, path: str, old_blob: Optional[str]) -> FileDiff:
    """Diff the working copy of `path` against `old_blob` (None = file was new)."""
    full = Path(root) / path
    new = hash_object(root, path) if full.exists() else None
    return diff_blobs(root, old_blob, new, path)


def diff_head(root: PathLike, path: str) -> FileDiff:
    """Diff the working copy of `path` against its version in the last commit."""
    return diff_file(root, path, head_blob(root, path))


def changed_files(root: PathLike, staged: bool = False) -> list[str]:
    """Repo-relative paths changed vs HEAD (or, if `staged`, staged for commit).
    Untracked files are included when not staged."""
    if staged:
        out = _run(root, ["diff", "--cached", "--name-only", "-z", "--diff-filter=ACMRD"])
        return [p for p in out.decode("utf-8").split("\0") if p]
    names: list[str] = []
    try:
        out = _run(root, ["diff", "HEAD", "--name-only", "-z", "--diff-filter=ACMRD"])
    except GitError:  # no commits yet
        out = _run(root, ["diff", "--name-only", "-z"])
    names += [p for p in out.decode("utf-8").split("\0") if p]
    out = _run(root, ["ls-files", "--others", "--exclude-standard", "-z"])
    names += [p for p in out.decode("utf-8").split("\0") if p]
    return sorted(set(names))


def list_files(root: PathLike) -> list[str]:
    """Repo-relative paths of all tracked files plus untracked, non-ignored ones."""
    out = _run(root, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"])
    return sorted({p for p in out.decode("utf-8").split("\0") if p})


def has_head(root: PathLike) -> bool:
    """True when the repository has at least one commit."""
    try:
        _run(root, ["rev-parse", "--verify", "-q", "HEAD"])
        return True
    except GitError:
        return False


def export_head(root: PathLike, dest: PathLike) -> None:
    """Write the files of the last commit (HEAD) into the existing directory `dest`."""
    data = _run(root, ["archive", "--format=tar", "HEAD"])
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(str(dest), filter="data") if hasattr(tarfile, "data_filter") else tar.extractall(str(dest))


def export_index(root: PathLike, dest: PathLike) -> None:
    """Write the staged content (the git index) into the existing directory `dest`.
    The working tree and the index itself are not touched."""
    prefix = str(Path(dest).resolve()).replace("\\", "/").rstrip("/") + "/"
    _run(root, ["checkout-index", "-a", "-f", f"--prefix={prefix}"])
