import subprocess
from pathlib import Path

import pytest

from relcheck import hook
from relcheck.hook import HookInstallError, install_hook, run_hook, shim_text


def _git_init(path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    return path


def test_shim_uses_installing_interpreter_with_lf_endings():
    text = shim_text()
    assert text.startswith("#!/bin/sh\n")
    assert "\r" not in text
    body = [line for line in text.splitlines() if line and not line.startswith("#")]
    assert body[-1] == 'exec "$PY" -m relcheck hook "$@"'
    assert body[0].startswith("PY='") and body[1] == '[ -x "$PY" ] || PY=python'
    assert "\\" not in body[0]


def test_install_writes_shim_into_git_hooks(tmp_path):
    repo = _git_init(tmp_path)
    target = install_hook(repo)
    assert target.name == "pre-commit"
    assert target.parent.name == "hooks"
    raw = target.read_bytes()
    assert b"\r\n" not in raw
    assert raw.decode("utf-8") == shim_text()


@pytest.mark.skipif(hook.os.name == "nt", reason="POSIX file mode")
def test_install_makes_shim_executable(tmp_path):
    target = install_hook(_git_init(tmp_path))
    assert target.stat().st_mode & 0o111


def test_reinstall_over_own_shim_is_allowed(tmp_path):
    repo = _git_init(tmp_path)
    install_hook(repo)
    target = install_hook(repo)
    assert target.read_text(encoding="utf-8") == shim_text()


def test_foreign_hook_is_left_alone(tmp_path):
    repo = _git_init(tmp_path)
    hooks = hook.hooks_dir(repo)
    hooks.mkdir(parents=True, exist_ok=True)
    foreign = hooks / "pre-commit"
    foreign.write_text("#!/bin/sh\necho lint\n", encoding="utf-8")
    with pytest.raises(HookInstallError):
        install_hook(repo)
    assert foreign.read_text(encoding="utf-8") == "#!/bin/sh\necho lint\n"


class _FakeRunner:
    def __init__(self, returncode):
        self.returncode = returncode
        self.calls = []

    def __call__(self, argv, cwd):
        self.calls.append((argv, cwd))
        return subprocess.CompletedProcess(argv, self.returncode)


@pytest.mark.parametrize("code", [0, 1, 2])
def test_run_hook_passes_exit_code_through(tmp_path, code):
    runner = _FakeRunner(code)
    assert run_hook(tmp_path, runner=runner) == code
    argv, cwd = runner.calls[0]
    assert argv[1:5] == ["-m", "relcheck", "check", "--staged"]
    assert cwd == tmp_path
