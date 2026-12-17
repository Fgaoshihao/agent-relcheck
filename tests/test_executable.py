import sys
from pathlib import Path

from relcheck.checks.base import CheckContext
from relcheck.checks.executable import ExecutableRunner
from relcheck.model import Check, CheckType, Config, Edge, Kind, Section, Source, Status


def _ctx(root: Path) -> CheckContext:
    s = Section(id="s1", file="a.py", lines=(1, 1))
    return CheckContext(repo_root=root, config=Config(), from_section=s, to_section=s,
                        old_text={}, new_text={})


def _edge(spec: str) -> Edge:
    return Edge(id="e1", from_="s1", to="s2", kind=Kind.CONTRACT, source=Source.HUMAN, check=Check(CheckType.EXECUTABLE, spec))


def _script(root: Path, name: str, body: str) -> str:
    (root / name).write_text(body, encoding="utf-8")
    return name


def test_exit_zero_passes(tmp_path):
    spec = _script(tmp_path, "ok.py", "print('fine')\n")
    r = ExecutableRunner().run(_edge(spec), _ctx(tmp_path))
    assert r.status is Status.PASS
    assert r.check == spec


def test_nonzero_exit_fails_with_json_details(tmp_path):
    body = ("import json, sys\n"
            "print(json.dumps({'expected': 'page 2', 'actual': 'page 3', 'hint': 'off by one'}))\n"
            "sys.exit(1)\n")
    spec = _script(tmp_path, "bad.py", body)
    r = ExecutableRunner().run(_edge(spec), _ctx(tmp_path))
    assert r.status is Status.FAIL
    assert r.expected == "page 2"
    assert r.actual == "page 3"
    assert r.hint == "off by one"


def test_plain_text_failure_uses_stderr(tmp_path):
    spec = _script(tmp_path, "err.py", "import sys\nsys.stderr.write('boom\\n')\nsys.exit(1)\n")
    r = ExecutableRunner().run(_edge(spec), _ctx(tmp_path))
    assert r.status is Status.FAIL
    assert "boom" in r.message
    assert r.evidence["exit_code"] == 1


def test_exit_two_is_error(tmp_path):
    spec = _script(tmp_path, "two.py", "import sys\nsys.stderr.write('setup broke\\n')\nsys.exit(2)\n")
    r = ExecutableRunner().run(_edge(spec), _ctx(tmp_path))
    assert r.status is Status.ERROR
    assert "setup broke" in r.message


def test_exit_three_needs_human(tmp_path):
    body = "import json, sys\nprint(json.dumps({'message': 'looks odd', 'hint': 'ask a person'}))\nsys.exit(3)\n"
    r = ExecutableRunner().run(_edge(_script(tmp_path, "three.py", body)), _ctx(tmp_path))
    assert r.status is Status.NEEDS_HUMAN
    assert "looks odd" in r.message and r.hint == "ask a person"


def test_unknown_exit_code_is_error(tmp_path):
    spec = _script(tmp_path, "seven.py", "import sys\nsys.exit(7)\n")
    r = ExecutableRunner().run(_edge(spec), _ctx(tmp_path))
    assert r.status is Status.ERROR and "unexpected code 7" in r.message


def test_python_crash_is_error_not_fail(tmp_path):
    spec = _script(tmp_path, "crash.py", "raise RuntimeError('kaboom')\n")
    r = ExecutableRunner().run(_edge(spec), _ctx(tmp_path))
    assert r.status is Status.ERROR
    assert "kaboom" in r.message


def test_runs_from_repo_root(tmp_path):
    (tmp_path / "marker.txt").write_text("x")
    spec = _script(tmp_path, "cwd.py",
                   "import os, sys\nsys.exit(0 if os.path.exists('marker.txt') else 1)\n")
    assert ExecutableRunner().run(_edge(spec), _ctx(tmp_path)).status is Status.PASS


def test_missing_command_is_error(tmp_path):
    r = ExecutableRunner().run(_edge("no-such-command-relcheck --x"), _ctx(tmp_path))
    assert r.status is Status.ERROR


def test_timeout_is_error(tmp_path):
    spec = _script(tmp_path, "slow.py", "import time\ntime.sleep(5)\n")
    r = ExecutableRunner(timeout=0.2).run(_edge(spec), _ctx(tmp_path))
    assert r.status is Status.ERROR
    assert "timed out" in r.message


def test_python_spec_uses_current_interpreter(tmp_path):
    spec = _script(tmp_path, "py.py", f"import sys\nsys.exit(0 if sys.executable else 1)\n")
    assert ExecutableRunner().run(_edge(spec), _ctx(tmp_path)).status is Status.PASS
    assert sys.executable


def test_python_script_reports_unicode_through_legacy_pipe(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    spec = _script(tmp_path, "report.py", """print('{"actual":"第 1 页"}')
raise SystemExit(1)
""")
    result = ExecutableRunner().run(_edge(spec), _ctx(tmp_path))
    assert result.status is Status.FAIL and result.actual == "第 1 页"


def test_windows_quoted_paths_keep_backslashes_without_literal_quotes(monkeypatch):
    from types import SimpleNamespace
    from relcheck.checks import executable

    monkeypatch.setattr(executable, "os", SimpleNamespace(name="nt"))
    spec = r'"C:\Program Files\Python\python.exe" "checks\old path.py" ""'
    assert executable.split_command(spec) == [
        r"C:\Program Files\Python\python.exe", r"checks\old path.py", ""
    ]


def test_zero_test_discovery_identified_across_python_versions(tmp_path):
    spec = f'"{sys.executable}" -m unittest discover -s . -p no_matches_*.py'
    result = ExecutableRunner().run(_edge(spec), _ctx(tmp_path))
    assert result.status is Status.ERROR and result.evidence["no_tests"]
    assert "No tests ran" in result.message


def test_known_runner_evidence_is_scoped_to_its_invocation(tmp_path, monkeypatch):
    from subprocess import CompletedProcess
    from relcheck.report.agent import format_agent_report
    from relcheck.checks import executable

    def check(spec, stdout="", stderr="", code=0):
        def run(argv, **kwargs):
            return CompletedProcess(argv, code, stdout, stderr)
        monkeypatch.setattr(executable.subprocess, "run", run)
        return ExecutableRunner().run(_edge(spec), _ctx(tmp_path))

    summary = "Ran 0 tests in 0.000s\n\nOK\n"
    assert check("python3 -m unittest", stderr=summary).status is Status.ERROR
    assert check("python3 custom.py", stderr=summary).status is Status.PASS
    assert check("python3 -m pytest -k none", code=5).evidence["no_tests"]
    assert check("custom", code=5).status is Status.ERROR
    none = "ok  \texample.org/demo\t0.020s [no tests to run]\n"
    empty = "?   \texample.org/empty\t[no test files]\n"
    good = "ok  \texample.org/other\t(cached)\n"
    spec = "go test ./... -run ^TestMissing$"
    result = check(spec, none + empty)
    assert result.status is Status.ERROR and result.evidence["exit_code"] == 0
    assert "No tests ran" in format_agent_report([result])
    assert check(spec, none + empty + good).status is Status.PASS
    assert check(spec, empty).status is Status.ERROR
    assert check("go test -run Missing", "testing: warning: no tests to run\nPASS\n" + good).status is Status.ERROR
    assert check("go test -bench .", none).status is Status.PASS
    assert check("custom", none).status is Status.PASS
    assert check(spec, none, code=1).status is Status.FAIL
    assert check(spec, none + "=== RUN   TestReal\n").status is Status.PASS
    event = '{"Action":"output","Output":"ok  \\texample.org/demo\\t0.020s [no tests to run]\\n"}\n'
    assert check(spec + " -json", event).status is Status.ERROR
    assert check(spec + " -json", event + '{"Action":"run","Test":"TestReal"}').status is Status.PASS
