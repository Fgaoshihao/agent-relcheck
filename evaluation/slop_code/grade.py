"""Offline SCBench adapter. Run only inside a disposable evaluator.

Run with python -I -B grade.py --problem .../file_backup --workspace ... --checkpoint N.
Use a writable copy of the submission, separate from solver sessions, with no network
or credentials. The original problem tree is read-only. Stdout contains counts and
opaque case IDs only. A failed solution returns 0 with strict=false, infra returns 2.
"""
import argparse
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
from tempfile import TemporaryDirectory
from time import monotonic

ENTRIES = {"file_backup": "backup_scheduler", "database_migration": "migration_tool"}


class InvalidRun(Exception):
    """A fixed category, never an exception or a test name from pytest."""


def counts(results):
    return {"passed": sum(results), "failed": len(results) - sum(results), "total": len(results)}


class Capture:
    """Mirror SCBench PytestRunner._determine_group_type for the pinned CLI tasks."""

    def __init__(self, checkpoint):
        self.checkpoint = checkpoint
        self.groups = {}
        self.outcomes = {}
        self.invalid = False

    def pytest_collection_finish(self, session):
        for item in session.items:
            origin = item.path.stem
            if origin != f"test_checkpoint_{self.checkpoint}":
                group = "regression"
            elif item.get_closest_marker("error"):
                group = "error"
            elif item.get_closest_marker("functionality"):
                group = "functionality"
            else:
                group = "core"
            self.groups[item.nodeid] = group

    def pytest_runtest_logreport(self, report):
        if report.when == "call":
            self.outcomes[report.nodeid] = report.outcome
        elif report.failed:
            self.invalid = True
        elif report.skipped:
            self.outcomes[report.nodeid] = "skipped"

    def summary(self, exit_code):
        if exit_code not in (0, 1) or self.invalid or self.outcomes.keys() != self.groups.keys():
            raise InvalidRun("pytest_incomplete")
        rows = {key: value == "passed" for key, value in self.outcomes.items() if value != "skipped"}
        expected = {f"test_checkpoint_{n}.py" for n in range(1, self.checkpoint + 1)}
        if {Path(key.split("::", 1)[0]).name for key in rows} != expected:
            raise InvalidRun("missing_checkpoint")
        current = counts([ok for k, ok in rows.items() if self.groups[k] != "regression"])
        prior = counts([ok for k, ok in rows.items() if self.groups[k] == "regression"])
        core = counts([ok for k, ok in rows.items() if self.groups[k] == "core"])
        if not core["total"] or bool(exit_code) != (False in rows.values()):
            raise InvalidRun("inconsistent_pytest_result")
        ids = {"passed": [], "failed": []}
        for key, ok in rows.items():
            ids["passed" if ok else "failed"].append(sha256(key.encode()).hexdigest()[:24])
        return {
            "status": "graded", "checkpoint": self.checkpoint,
            "strict": all(rows.values()), "iso": not current["failed"], "core": not core["failed"],
            "current": current, "regression": prior, "current_core": core, "total": counts(rows.values()),
            "case_ids": {key: sorted(values) for key, values in ids.items()},
        }


def grade(problem, workspace, checkpoint, python):
    import pytest
    import yaml

    config = yaml.safe_load((problem / "config.yaml").read_text())
    name = f"checkpoint_{checkpoint}"
    task = config["name"]
    if (task not in ENTRIES or config["entry_file"] != ENTRIES[task]
            or name not in config["checkpoints"]
            or not config["checkpoints"][name].get("include_prior_tests", True)):
        raise InvalidRun("unexpected_problem")
    if not python.is_file() or not os.access(python, os.X_OK):
        raise InvalidRun("missing_interpreter")

    # The runner copies only test modules up to this checkpoint, plus their data.
    # Do not allow a solver's own pytest config, conftest or test tree into collection.
    source = problem / "tests"
    target = workspace / ".evaluation_tests"
    target.mkdir()
    try:
        for n in range(1, checkpoint + 1):
            shutil.copy2(source / f"test_checkpoint_{n}.py", target)
        shutil.copy2(source / "conftest.py", target)
        if task == "file_backup":
            shutil.copytree(source / "data", target / "data")
            shutil.copytree(problem / "files", target / "assets" / "files")
        else:
            shutil.copytree(source / "assets", target / "assets")
        config_path = target / "pytest.ini"
        config_path.write_text("[pytest]\nmarkers =\n    functionality\n    error\n    regression\n")
        os.environ.pop("PYTEST_ADDOPTS", None)
        os.environ.pop("PYTEST_PLUGINS", None)
        os.environ.update(
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            PYTHONDONTWRITEBYTECODE="1",
            SCBENCH_ASSETS_DIR=".evaluation_tests/assets",
        )
        if task == "file_backup":
            os.environ["SCBENCH_ASSET_FILES"] = ".evaluation_tests/assets/files"
        entrypoint = shlex.join([str(python), ENTRIES[task] + ".py"])
        recorder = Capture(checkpoint)
        with TemporaryDirectory() as tmp:
            # A default macOS volume merges case-distinct file fixtures
            # and fails even the reference implementation.
            (Path(tmp) / "probe").touch()
            if (Path(tmp) / "PROBE").exists():
                raise InvalidRun("case_insensitive_tempdir")
            os.chdir(workspace)
            code = pytest.main([
                "-p", "pytest_timeout", "-p", "no:cacheprovider", "-q", "--tb=no",
                "-c", str(config_path), f"--rootdir={workspace}", f"--confcutdir={target}",
                f"--basetemp={tmp}/cases", f"--timeout={int(config['timeout'])}",
                f"--checkpoint={name}", f"--entrypoint={entrypoint}", str(target),
            ], plugins=[recorder])
        return recorder.summary(code)
    finally:
        shutil.rmtree(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--checkpoint", type=int, required=True, choices=range(1, 6))
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    args = parser.parse_args()
    start = monotonic()
    try:
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            result = grade(args.problem.resolve(), args.workspace.resolve(),
                           args.checkpoint, args.python.absolute())
    except Exception as exc:
        failure = str(exc) if isinstance(exc, InvalidRun) else type(exc).__name__
        result = {"status": "infra_invalid", "checkpoint": args.checkpoint, "error": failure}
    result["duration_seconds"] = round(monotonic() - start, 3)
    print(json.dumps(result, separators=(",", ":")))
    return 0 if result["status"] == "graded" else 2


if __name__ == "__main__":
    sys.exit(main())
