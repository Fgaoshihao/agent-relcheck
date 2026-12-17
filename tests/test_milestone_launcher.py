"""Test macOS shell control flow entirely against local stubs."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest

from evaluation.swe_milestone import adapter


@pytest.mark.skipif(not Path("/bin/bash").is_file() or not Path("/tmp").is_dir(), reason="Unix shell")
@pytest.mark.parametrize("failure,project,preflight", [
    *((failure, "navidrome", False) for failure in ("", "check", "probe", "network", "run")),
    ("", "scikit-learn", True), ("", "scikit-learn", False),
])
def test_mac_launcher_flow(tmp_path, failure, project, preflight):
    parent = tmp_path / "带 空格"
    here = parent / "repo/evaluation/swe_milestone"
    here.mkdir(parents=True)
    script = here / "start-macos.command"
    shutil.copy2(Path(adapter.__file__).with_name(script.name), script)
    state = parent / ".relcheck-milestone"
    rt = state / "runtime"
    (rt / "oci").mkdir(parents=True)
    if failure != "probe":
        (rt / "rc.yaml").write_text("fixture")
    for name in ("index.json", "manifest.json"):
        (rt / "oci" / name).write_text("{}")

    def stub(path, code):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/bash\nset -eu\n" + code)
        path.chmod(0o700)

    stub(rt / "bin/limactl", 'echo "vm $1" >> "$RECORD"\n')
    stub(rt / "bin/docker", '[ "$1" != info ]\n')
    stub(state / "venv/bin/python", """
if [ "$1" = -c ]; then
    [ "$3" = "$PROJECT" ] || exit 9
    echo probe >> "$RECORD"
    [ "$FAIL" != probe ]
elif [ "$2" = evaluation.swe_milestone.mac_network ]; then
    [ "$3" = --project ] && [ "$4" = "$PROJECT" ] || exit 9
    echo network >> "$RECORD"
    [ "$FAIL" != network ]
else
    echo offline >> "$RECORD"
fi
""")
    stub(here / "run.sh", """
[ -z "${UNIFIED_API_KEY:-}" ] && [ -z "${UNIFIED_BASE_URL:-}" ] || exit 9
[[ "$*" == *"--use-host-login"* && "$*" == *"--model gpt-6-luna"* ]] || exit 9
[[ "$*" == *"--project $PROJECT "* && "$*" == *"--name $PAIR "* ]] || exit 9
if [ "$PROJECT" = scikit-learn ]; then
    [[ "$*" == *"--first-arm relcheck "* && "$DOCKER_HOST" == */rc-sklearn/sock/docker.sock ]] || exit 9
else
    [[ "$*" == *"--first-arm baseline "* && "$DOCKER_HOST" == */rc/sock/docker.sock ]] || exit 9
fi
if [ "$1" = run ]; then
    [[ "$*" == *"--output $RELCHECK_MILESTONE_HOME/$PAIR.json" ]] || exit 9
fi
echo "$1" >> "$RECORD"
[ "$FAIL" != "$1" ]
""")
    log = tmp_path / "commands"
    with tempfile.TemporaryDirectory(prefix="relcheck-vm.", dir="/tmp") as temp:
        (rt / "lima-home").write_text(temp)
        env = {"FAIL": failure, "RECORD": str(log), "PATH": os.defpath,
               "UNIFIED_API_KEY": "dummy", "UNIFIED_BASE_URL": "https://invalid.example"}
        env.update(PROJECT=project, PAIR="nav_luna_guided" if project == "navidrome" else "sklearn_luna_selective")
        args = [] if project == "navidrome" else ["--project", project]
        if preflight:
            args.insert(0, "--preflight-only")
        proc = subprocess.run(["/bin/bash", str(script), *args], env=env, capture_output=True, timeout=15)
    expected = ["vm create", "vm start", "offline", "check", "probe", "network", "run"]
    if project != "navidrome":
        expected.remove("offline")
    if preflight:
        expected.remove("run")
    if failure:
        expected = expected[: expected.index(failure) + 1]
    assert log.read_text().splitlines() == [*expected, "vm stop"]
    assert (proc.returncode != 0) == bool(failure)
