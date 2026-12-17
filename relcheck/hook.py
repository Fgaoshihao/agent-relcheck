"""Git pre-commit hook: a small shim that runs `python -m relcheck hook` with the interpreter that installed it
(falling back to `python` if that path is gone).

The shim is POSIX sh, so Git for Windows runs it with its bundled shell. It is written
with LF line endings, because a CRLF shebang breaks on Windows.
`run_hook` runs the check and returns its exit code unchanged (0 ok, 1 failed, 2 needs a human).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Sequence

MARKER = "# relcheck pre-commit shim"
HOOK_NAME = "pre-commit"

# Arguments for the check the hook runs: `relcheck check --staged` (see engine.Engine.check_staged): the staged content against HEAD.
HOOK_CHECK_ARGS: tuple[str, ...] = ("check", "--staged")


class HookInstallError(RuntimeError):
    """A pre-commit hook exists that relcheck did not install."""


def shim_text() -> str:
    """Return the exact text of the pre-commit shim."""
    py = Path(sys.executable).as_posix().replace("'", "'\\''")
    return (f"#!/bin/sh\n{MARKER}\nPY='{py}'\n"
            f'[ -x "$PY" ] || PY=python\n'
            f'exec "$PY" -m relcheck hook "$@"\n')


def hooks_dir(repo_root: Path) -> Path:
    """Return the hooks directory git uses for the repository at `repo_root`."""
    out = subprocess.run(
        ["git", "rev-parse", "--git-path", "hooks"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    path = Path(out.stdout.strip())
    return path if path.is_absolute() else repo_root / path


def install_hook(repo_root: Path) -> Path:
    """Write the pre-commit shim and return its path.

    Re-installing over relcheck's own shim is allowed. A hook written by someone else
    is left untouched and raises HookInstallError.
    """
    target = hooks_dir(repo_root) / HOOK_NAME
    if target.exists():
        existing = target.read_text(encoding="utf-8", errors="replace")
        if MARKER not in existing:
            raise HookInstallError(
                f"{target} exists and was not written by relcheck; "
                "move it aside or call relcheck from it by hand"
            )
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(shim_text())
    if os.name != "nt":
        target.chmod(0o755)
    return target


def run_hook(
    repo_root: Path,
    *,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> int:
    """Run the relationship check in `repo_root` and return its exit code."""
    from .catalog import sources
    from .git import GitError
    try:
        manifest, _ = sources(repo_root / "relations.toml", staged=True)
    except GitError:
        # Outside a repository the legacy graph command reports its own error.
        manifest = False
    check = ("verify", "--staged") if manifest else HOOK_CHECK_ARGS
    argv: Sequence[str] = [sys.executable, "-m", "relcheck", *check]
    proc = runner(list(argv), cwd=repo_root)
    return proc.returncode
