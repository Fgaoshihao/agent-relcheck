"""Executable checks: run the command attached to an edge, from the repo root.

Check script exit codes:

* 0  pass
* 1  fail: the relationship does not hold (agent report; overall exit 1)
* 2  error: the check itself broke (human report; overall exit 2)
* 3  needs human review (human report; overall exit 2)
* anything else is an error

An uncaught exception in a `.py` script counts as 2. The command may print a JSON object
with `expected`, `actual`, `message` and `hint` keys; those go into the report.
A command that cannot run, or that times out, is also an ERROR (see model.exit_code).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import shlex
from pathlib import Path
from typing import Optional

from relcheck.checks.base import CheckContext, CheckRunner
from relcheck.model import Edge, Result, Status

DEFAULT_TIMEOUT = 60.0  # seconds
RUNNER = Path(__file__).resolve().parent.parent / "_run_check.py"


def split_command(spec: str) -> list[str]:
    """Use the same arguments for tracking check sources and running them."""
    if os.name != "nt":
        return shlex.split(spec)
    # Non-POSIX mode preserves Windows backslashes but also leaves grouping
    # quotes in each token. subprocess adds its own quotes for an argv list.
    args = shlex.split(spec, posix=False)
    return [arg[1:-1] if len(arg) >= 2 and arg[0] in "\"'" and arg[-1] == arg[0]
            else arg for arg in args]


def _argv(spec: str) -> list[str]:
    """A `.py` spec runs under the current interpreter; anything else is split like a shell command."""
    if spec.endswith(".py") and " " not in spec:
        return [sys.executable, "-B", str(RUNNER), spec]
    return split_command(spec)


def _tail(text: str, lines: int = 20) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def _parse_json(stdout: str) -> dict:
    """Return the JSON object printed on stdout, or {} if there is none."""
    try:
        data = json.loads(stdout)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _text(value: object) -> Optional[str]:
    if value is None:
        return None
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _no_tests(argv: list[str], proc: subprocess.CompletedProcess) -> bool:
    """Only reject explicit empty selections from recognized test runners."""
    program = Path(argv[0]).name.lower().removesuffix(".exe")
    if re.fullmatch(r"python[\d.]*", program) and "-m" in argv:
        module = argv[argv.index("-m") + 1:][:1]
        if module == ["unittest"]:
            return bool(re.search(r"(?m)^Ran 0 tests in [\d.]+s\r?$", proc.stderr))
        if module == ["pytest"]:
            return proc.returncode == 5
    if program in {"pytest", "py.test"}:
        return proc.returncode == 5
    if program != "go" or argv[1:2] != ["test"] or proc.returncode != 0:
        return False
    if any(arg.split("=", 1)[0] in {"-bench", "-fuzz", "-list", "-c"} for arg in argv[2:]):
        return False

    # A recursive invocation can legitimately mix tested and empty packages.
    # In local directory mode Go may only emit a warning before PASS.
    empty = tested = warnings = 0
    json_mode = any(arg in {"-json", "-json=true"} for arg in argv[2:])
    for line in proc.stdout.splitlines():
        if json_mode:
            event = _parse_json(line)
            if event.get("Action") == "run" and event.get("Test"):
                return False
            if event.get("Action") != "output" or event.get("Test"):
                continue
            line = str(event.get("Output", "")).rstrip()
        if line.startswith("=== RUN "):
            return False
        if line == "testing: warning: no tests to run":
            warnings += 1
        if re.match(r"^(?:ok|\?)\s+\S+\s+", line):
            if "[no tests to run]" in line or "[no test files]" in line:
                empty += 1
            elif line.startswith("ok"):
                tested += 1
    return (empty > 0 and tested == 0) or (warnings > 0 and empty == 0 and tested <= 1)


class ExecutableRunner(CheckRunner):
    def __init__(self, timeout: float = DEFAULT_TIMEOUT):
        self.timeout = timeout

    def run(self, edge: Edge, ctx: CheckContext) -> Result:
        spec = edge.check.spec
        base = dict(edge_id=edge.id, check=spec)
        try:
            argv = _argv(spec)
            if not argv:
                return Result(status=Status.ERROR, message="empty check command", **base)
            proc = subprocess.run(
                argv, cwd=str(ctx.repo_root), capture_output=True,
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                encoding="utf-8", errors="replace", timeout=self.timeout, check=False,
            )
        except subprocess.TimeoutExpired:
            return Result(status=Status.ERROR,
                          message=f"check timed out after {self.timeout:g}s", **base)
        except (OSError, ValueError) as exc:
            return Result(status=Status.ERROR, message=f"could not run check: {exc}", **base)

        if _no_tests(argv, proc):
            return Result(status=Status.ERROR, message="No tests ran.",
                          hint="Check the test name, package or discovery pattern, then retry.",
                          evidence={"exit_code": proc.returncode, "no_tests": True}, **base)
        if proc.returncode == 0:
            return Result(status=Status.PASS, message="check passed", **base)

        data = _parse_json(proc.stdout)
        # stdout that was parsed as JSON is not repeated as the message
        output = _tail(proc.stderr) or ("" if data else _tail(proc.stdout))
        message = _text(data.get("message")) or output or f"exit code {proc.returncode}"
        if proc.returncode == 1:
            status = Status.FAIL
        elif proc.returncode == 3:
            status = Status.NEEDS_HUMAN
            message = f"check asks for human review: {message}"
        else:  # 2, or a code that is not part of the protocol
            status = Status.ERROR
            if proc.returncode != 2:
                message = f"check exited with unexpected code {proc.returncode}: {message}"
        return Result(
            status=status,
            message=message,
            expected=_text(data.get("expected")),
            actual=_text(data.get("actual")),
            hint=_text(data.get("hint")) or "",
            evidence={"exit_code": proc.returncode, "stdout": _tail(proc.stdout)},
            **base,
        )
