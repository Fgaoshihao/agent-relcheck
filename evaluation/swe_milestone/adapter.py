"""Run the complete pinned SWE-Milestone worker in a dedicated process.

Only the treatment worker gets a different agent runner. The official data,
queue, network quarantine, snapshotting and evaluator stay in the harness.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

REPO = "navidrome_navidrome_v0.57.0_v0.58.0"
PROJECTS = {"navidrome": REPO, "scikit-learn": "scikit-learn_scikit-learn_1.5.2_1.6.0"}
VERSION = "v1.0.2"
UPSTREAM_REV = "17a8f1593e172e26b36cea15e2b30fb9536c93f5"
PROJECT = Path(__file__).resolve().parents[2]
EVENTS = "/tmp/relcheck-events.jsonl"
HINT = (
    "\n\nUse $relcheck for fragile design choices. Run `$HOME/.relcheck-tool/bin/relcheck` "
    "as the CLI. For existing relations, `list --outline` shows locations and assigned IDs. "
    "Check edits before revising relations. "
    "Keep tool files out of submissions."
)


def _tool_digest(payload, hint=None):
    """Pin the tool, Skill and initial guidance for the lifetime of the trial."""
    return hashlib.sha256(payload + (HINT if hint is None else hint).encode()).hexdigest()


def command(*, harness, data_root, trial_name, arm, model, timeout, effort="medium", project="navidrome",
            agent_version=None, python=sys.executable, plan=False, use_host_login=False):
    """Return an argv for one foreground worker. No keys appear in the argv."""
    argv = [str(python), str(Path(__file__).resolve()), "--harness", str(Path(harness).resolve()),
            "--data-root", str(Path(data_root).resolve()), "--trial-name", trial_name,
            "--project", project, "--arm", arm, "--model", model, "--timeout", str(timeout), "--effort", effort]
    if agent_version:
        argv += ["--agent-version", agent_version]
    if plan:
        argv.append("--plan")
    if use_host_login:
        argv.append("--use-host-login")
    return argv


def _payload():
    """Allowlist sources only. Never transfer evaluation files or relation seeds."""
    skill = PROJECT / ".agents/skills/relcheck"
    paths = [*sorted((PROJECT / "relcheck").rglob("*.py")),
             skill / "SKILL.md", skill / "agents/openai.yaml"]
    files = {p.relative_to(PROJECT).as_posix(): p.read_text(encoding="utf-8") for p in paths
             if not p.is_symlink() and p.resolve().is_relative_to(PROJECT)}
    if len(files) != len(paths) or "relcheck/__main__.py" not in files:
        raise ValueError("Unexpected or missing RelCheck package files")
    return json.dumps(files, sort_keys=True).encode()


# Tool code stays outside the submitted source directories. The CLI
# runs as the benchmark's non-root agent user, including its installation probe.
_INSTALL = r"""
import json, os, pathlib, subprocess, sys
P = pathlib.Path
tool = P.home() / ".relcheck-tool"
files = json.load(sys.stdin)
files["bin/relcheck"] = ('#!/bin/sh\nexport PYTHONPATH="$HOME/.relcheck-tool${PYTHONPATH:+:$PYTHONPATH}"\n'
                         'export RELCHECK_EVENTS="${RELCHECK_EVENTS:-/tmp/relcheck-events.jsonl}"\n'
                         'exec python3 -m relcheck "$@"\n')
for name, text in files.items():
    path = (P.cwd() if name.startswith(".agents/") else tool) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != text.encode():
            raise RuntimeError(f"Conflicting tool files: {path}")
    else:
        with path.open("xb") as out:
            out.write(text.encode())
(tool / "bin/relcheck").chmod(0o755)
env = {"PYTHONPATH": os.pathsep.join(filter(None, [str(tool), os.getenv("PYTHONPATH")]))}
subprocess.run([str(tool / "bin/relcheck"), "--help"], check=True, stdout=subprocess.DEVNULL)
print(json.dumps(env))
"""


def _install(container, payload):
    # An empty collected file means zero recorded actions. A missing file
    # means collection failed. Never truncate earlier events on resume.
    script = _INSTALL + f"\nP({EVENTS!r}).touch(exist_ok=True)\n"
    result = subprocess.run(
        ["docker", "exec", "-i", "--user", "fakeroot", "-e", "HOME=/home/fakeroot",
         "-w", "/testbed", container, "python3", "-I", "-c", script],
        input=payload, stdout=subprocess.PIPE, check=True, timeout=90,
    )
    env = json.loads(result.stdout)
    # Go's isolation policy resets PATH at every login. Leave it untouched.
    return ["-e", "PYTHONPATH=" + env["PYTHONPATH"],
            "-e", "RELCHECK_EVENTS=" + EVENTS]


def _collect(container, trial):
    # Read only the opted-in CLI event log, as the unprivileged agent user.
    result = subprocess.run(
        ["docker", "exec", "--user", "fakeroot", container, "sh", "-ec",
         'test -f "$1" && test ! -L "$1" && test "$(wc -c < "$1")" -le 16777216 && cat "$1"',
         "sh", EVENTS], stdout=subprocess.PIPE, timeout=30,
    )
    if result.returncode == 0:
        (trial / "relcheck-events.jsonl").write_bytes(result.stdout)
    else:
        print("No usable RelCheck event file in the agent container.", file=sys.stderr)


# npm @openai/codex@0.177.4-linux-x64, dist.integrity (SHA-512).
LOCAL_CLI_VERSION = "0.177.4"
CLI_INTEGRITY = ("DRvCCqRt4krDATyxcEYVHHniCshGkSlDOAyZXp0APe1y9F3ZFlDnNKZSnGVtQVU"
                 "PhjR/h5t4GeT8jCp/kUnfFw==")


def _check_cli(stream):
    digest = hashlib.sha512()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    if digest.digest() != base64.b64decode(CLI_INTEGRITY):
        raise ValueError("Codex Linux package integrity mismatch")
    stream.seek(0)


def _stage_cli(container, archive):
    """Supply the same verified CLI to both fresh containers before upstream initialization."""
    script = """
set -eu
mkdir -p /opt/relcheck-codex
tar -xzf - --no-same-owner -C /opt/relcheck-codex --strip-components=3 package/vendor/x86_64-unknown-linux-musl
ln -s /opt/relcheck-codex/bin/codex /usr/local/bin/codex
"""
    with archive.open("rb") as stream:
        _check_cli(stream)
        subprocess.run(["docker", "exec", "-i", container, "sh", "-c", script],
                       stdin=stream, check=True, timeout=180)
    result = subprocess.check_output(["docker", "exec", container, "codex", "--version"],
                                     text=True, timeout=30)
    if not re.search(r"(?<![\d.])" + re.escape(LOCAL_CLI_VERSION) + r"(?![\d.\-])", result):
        raise RuntimeError("Could not verify Codex CLI version")
    print(f"已在做题容器验证 Codex CLI {LOCAL_CLI_VERSION}。", flush=True)


def _mac_runtime(orchestrator, archive=None, *, proxy=False):
    """Apply the same VM resource and mount choices to both trial arms."""
    if proxy:
        if __package__:
            from . import mac_network
        else:
            import mac_network

    class GuestContainer(orchestrator.ContainerSetup):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            # The queue uses chown/chmod and docker cp. Keep Unix ownership
            # inside Linux, independent of macOS file sharing and umask.
            self.e2e_workspace_path = None

        def _ensure_python3(self):
            super()._ensure_python3()
            if archive is not None:
                _stage_cli(self.container_name, archive)

        def lock_network(self):
            if not proxy or self.repo_name != PROJECTS["scikit-learn"]:
                return super().lock_network()
            # Only the harness's short-lived root installation shell gets
            # proxy variables. No Docker environment or APT files are added.
            from harness.e2e import container_setup
            original = container_setup.apt_install_script

            def installer(packages):
                script = original(packages)
                if packages == "iptables":
                    return "export http_proxy=http://192.168.5.2:7897 https_proxy=http://192.168.5.2:7897\n" + script
                return script

            container_setup.apt_install_script = installer
            try:
                return super().lock_network()
            finally:
                container_setup.apt_install_script = original

        def _ensure_sni_sidecar(self):
            if proxy:
                mac_network.start_sidecar(self)
            return super()._ensure_sni_sidecar()

        def verify_network_lockdown(self):
            verified = super().verify_network_lockdown()
            if proxy:
                self.route_status = mac_network.verify_route(self)
            return verified

        def _verify_sni_tunnel(self):
            # Repeat the complete official probe on a transient endpoint
            # timeout. Never retry, suppress, or relax a failed isolation check.
            for attempt in range(3):
                try:
                    return super()._verify_sni_tunnel()
                except RuntimeError as exc:
                    if (attempt == 2 or not str(exc).startswith(
                            "SNI tunnel verification failed: pinned endpoint chatgpt.com did not ")):
                        raise
                    print("官方模型连接检查暂未通过，稍后重试完整检查。", file=sys.stderr)
                    time.sleep(3 * (attempt + 1))

        def get_agent_mounts(self):
            return super().get_agent_mounts() + ["-v", self.container_name + "-queue:/e2e_workspace"]

    class GuestEvaluator(orchestrator.PatchEvaluator):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            # Upstream uses the same knob for --cpus and test worker count.
            self.docker_cpus = min(self.docker_cpus, 4)

    orchestrator.ContainerSetup = GuestContainer
    orchestrator.PatchEvaluator = GuestEvaluator


def probe(project="navidrome"):
    """Smoke-test the actual tool payload without any model, mounts, or credentials."""
    image = f"swe-milestone/{PROJECTS[project]}__base-offline:{VERSION}"
    script = _INSTALL + """
assert json.loads(subprocess.check_output([str(tool / 'bin/relcheck'), 'list', '--json'])) == []
"""
    subprocess.run(["docker", "run", "--rm", "--pull=never", "--network", "none", "-i",
                    "--user", "65534:65534", "-e", "HOME=/tmp", "-w", "/tmp",
                    "--entrypoint", "python3", image, "-I", "-c", script],
                   input=_payload(), stdout=subprocess.DEVNULL, check=True, timeout=120)


def _copy_prompt(run_command, cmd, container, check=True):
    """Preserve private host logs while delivering both official prompt files."""
    if (len(cmd) != 4 or cmd[:2] != ["docker", "cp"] or cmd[3] not in {
            f"{container}:/tmp/agent_prompt.txt", f"{container}:/tmp/resume_message.txt"}):
        return run_command(cmd, check=check)
    content = Path(cmd[2]).read_bytes()
    if not content.strip():
        raise RuntimeError("Empty official prompt")
    # docker cp preserves mode but changes ownership to root. Under umask
    # 077 only the disposable copy inside this private directory is readable.
    path = cmd[3].split(":", 1)[1]
    with tempfile.TemporaryDirectory() as private:
        staged = Path(private) / Path(path).name
        staged.write_bytes(content)
        staged.chmod(0o444)
        result = run_command(["docker", "cp", str(staged), cmd[3]], check=True)
    delivered = subprocess.run(["docker", "exec", "--user", "fakeroot", container, "cat", path],
                               capture_output=True, timeout=20)
    if delivered.returncode or delivered.stdout != content:
        raise RuntimeError("Official prompt delivery failed")
    return result


def probe_prompts(container):
    """Verify initial and resumed prompt delivery without a task or login."""
    with tempfile.TemporaryDirectory() as scratch:
        for name in ("agent_prompt.txt", "resume_message.txt"):
            src = Path(scratch) / name
            src.write_bytes(b"Readability test\n")
            src.chmod(0o600)
            _copy_prompt(subprocess.run, ["docker", "cp", str(src), f"{container}:/tmp/{name}"],
                         container)
            if src.stat().st_mode & 0o077:
                raise RuntimeError("Host prompt permissions changed")


def _limit_credentials(worker, framework, allow_login, *, private_vm=False):
    """Never mount local settings or switch to personal credentials on API failure."""
    mounts = framework.get_container_mounts

    def filtered(self):
        original = mounts(self)
        result = []
        for arg in original:
            if ":/tmp/host-codex/" in arg:
                if not result or result[-1] != "-v":
                    raise RuntimeError("Unexpected Codex credential mount")
                if not (allow_login and not private_vm and arg.endswith(":/tmp/host-codex/auth.json:ro")):
                    result.pop()
                    continue
            result.append(arg)
        return result

    framework.get_container_mounts = filtered
    worker.E2EAgentRunner._refresh_codex_credentials = lambda self: False
    if allow_login and private_vm:
        # No home-directory file sharing with the VM. Use the official login
        # copy helper, once, after the isolated agent container is ready.
        target = "/home/fakeroot/.codex/auth.json"
        initialized = set()

        class LocalLoginRunner(worker.E2EAgentRunner):
            def _run_command(self, cmd, check=True):
                return _copy_prompt(super()._run_command, cmd, self.container_name, check)

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                initialized.add(self.container_name)
                if not self._copy_host_file_to_container(Path.home() / ".codex/auth.json", target):
                    raise RuntimeError("Could not initialize local Codex authentication")
                subprocess.run(["docker", "exec", "--user", "fakeroot", self.container_name,
                                "test", "-r", target], check=True, timeout=10)

        class LocalLoginTrial(worker.E2ETrialRunner):
            def cleanup(self):
                name = self.orchestrator.container_name
                try:
                    if name in initialized:
                        subprocess.run(["docker", "exec", "--user", "fakeroot", name,
                                        "rm", "-f", target], check=True, timeout=15)
                        initialized.discard(name)
                finally:
                    super().cleanup()

        worker.E2EAgentRunner = LocalLoginRunner
        worker.E2ETrialRunner = LocalLoginTrial


def _treatment(worker, payload):
    """Extend just the agent side of run_e2e, before it constructs the runner."""
    class ToolRunner(worker.E2EAgentRunner):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.tool_env = _install(self.container_name, payload)

        def _get_exec_env_vars(self):
            return super()._get_exec_env_vars() + self.tool_env

        def generate_prompt(self):
            return super().generate_prompt() + HINT

    class ToolTrial(worker.E2ETrialRunner):
        def cleanup(self):
            try:
                if self.agent_runner is not None:
                    _collect(self.orchestrator.container_name, self.orchestrator.trial_root)
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"Failed to collect RelCheck events: {exc}", file=sys.stderr)
            finally:
                super().cleanup()

    worker.E2EAgentRunner = ToolRunner
    worker.E2ETrialRunner = ToolTrial


def _args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--harness", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--project", choices=PROJECTS, default="navidrome")
    parser.add_argument("--trial-name", required=True)
    parser.add_argument("--arm", choices=["baseline", "relcheck"], required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--timeout", type=int, required=True)
    parser.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], default="medium")
    parser.add_argument("--agent-version")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--use-host-login", action="store_true",
                        help="Allow official Codex OAuth mounts if UNIFIED_API_KEY is unset")
    a = parser.parse_args(argv)
    # Upstream passes model in a shell command. Keep identifiers unambiguous.
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]*", a.model):
        parser.error("invalid model identifier")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*_[0-9]{3}", a.trial_name):
        parser.error("use a unique trial name ending in _NNN")
    if a.timeout <= 0:
        parser.error("timeout must be positive")
    if not a.plan and not os.getenv("UNIFIED_API_KEY"):
        if not (a.use_host_login and (Path.home() / ".codex/auth.json").is_file()):
            parser.error("set UNIFIED_API_KEY or explicitly allow a configured Codex host login")
        if os.getenv("UNIFIED_BASE_URL"):
            parser.error("host login requires the default endpoint")
    return a


def _setup_error(error):
    """Log locations and known failure categories only, never exception values or argv."""
    import traceback
    message = str(error)
    reason = "setup_failed"
    for token, code in (
        ("SNI tunnel verification failed: pinned endpoint", "model_tls_unreachable"),
        ("SNI tunnel verification failed", "isolation_check_failed"),
        ("Failed to start SNI tunnel", "model_sidecar_failed"),
        ("Network lockdown verification failed", "isolation_check_failed"),
        ("Failed to install iptables", "iptables_install_failed"),
        ("Failed to apply iptables", "iptables_setup_failed"),
        ("Could not verify Codex", "codex_install_failed"),
    ):
        if token in message:
            reason = code
            break
    return {"reason": reason, "error_type": type(error).__name__,
            "frames": [f"{Path(frame.filename).name}:{frame.lineno} {frame.name}"
                       for frame in traceback.extract_tb(error.__traceback__)[-6:]]}


def _check_selection(repo, trial, resume, project="navidrome"):
    # The version check pins HEAD, but a local prefix edit could still shrink the run.
    name = "selected_milestone_ids.txt"
    if project == "scikit-learn":
        # This release uses the entire catalog. Even an untracked selection
        # file would silently override the full task on a fresh trial.
        dirs = [repo, trial]
        if any((folder / override).exists() for folder in dirs for override in
               (name, "milestone_selection.txt", "additional_dependencies.csv", "non-graded_milestone_ids.txt")):
            raise SystemExit("Unexpected override in the full scikit-learn task")
        for filename in ("dependencies.csv", "milestones.csv"):
            pinned = subprocess.check_output(
                ["git", "-C", str(repo), "show", f"HEAD:{PROJECTS[project]}/{filename}"])
            for folder in dirs:
                file = folder / filename
                if (folder == repo or resume or file.exists()) and file.read_bytes() != pinned:
                    raise SystemExit("SWE-Milestone catalog or dependencies changed")
        with (repo / "milestones.csv").open(encoding="utf-8", newline="") as stream:
            return sorted(row["id"] for row in csv.DictReader(stream))
    expected = subprocess.check_output(
        ["git", "-C", str(repo), "show", f"HEAD:{REPO}/{name}"], text=True,
    ).splitlines()
    for directory in ([repo, trial] if resume else [repo]):
        if (directory / name).read_text(encoding="utf-8").splitlines() != expected:
            raise SystemExit("SWE-Milestone selection differs from the full official task")
    return expected


def main(argv=None):
    a = _args(argv)
    harness = a.harness.resolve()
    repo = a.data_root.resolve() / PROJECTS[a.project]
    trial = repo / "e2e_trial" / a.trial_name
    if subprocess.check_output(["git", "-C", str(harness), "rev-parse", "HEAD"],
                               text=True).strip() != UPSTREAM_REV:
        raise SystemExit(f"Use SWE-Milestone checkout {UPSTREAM_REV}")
    os.chdir(harness)
    sys.path.insert(0, str(harness))
    sys.dont_write_bytecode = True
    os.environ["SWE_MILESTONE_IMAGE_TAG"] = VERSION
    os.environ.pop("SWE_MILESTONE_DATA_VERSION_CHECK", None)
    from scripts import run_all
    from harness.e2e import run_e2e

    run_all.reject_legacy_env()
    run_all.check_data_version(repo, context="relcheck")
    run_e2e._preflight_ast_grep()
    run_e2e._preflight_filter_lists(repo)
    if a.agent_version:
        run_all.validate_agent_version("codex", a.agent_version)
    payload = _payload() if a.arm == "relcheck" else None
    profile = {"arm": a.arm, "model": a.model, "timeout": a.timeout, "effort": a.effort,
               "agent_version": a.agent_version, "harness": UPSTREAM_REV, "version": VERSION,
               "authentication": "api" if os.getenv("UNIFIED_API_KEY") else "host_login",
               "local_vm": os.getenv("RELCHECK_LOCAL_VM"),
               "tool_sha256": _tool_digest(payload) if payload else None}
    record = trial / "relcheck-profile.json"
    if a.project != "navidrome":
        profile["repo"] = repo.name
    if profile["local_vm"] == "4cpu-10g" and profile["authentication"] == "host_login":
        profile["network_route"] = "official-sni-chatgpt-lima-connect"
        profile["prompt_delivery"] = "verified-fakeroot"
    resume = (trial / "trial_metadata.json").is_file()
    if resume and (not record.is_file() or json.loads(record.read_text()) != profile
                   or (trial / "milestone_selection.txt").exists()):
        raise SystemExit("Refusing to resume an unrelated, partial-DAG or changed trial")
    ids = _check_selection(repo, trial, resume, a.project)
    policy = None if resume else run_all.resolve_runtime_policy(repo.name, harness)
    if policy and (policy.mode != "protected" or run_all.runtime_policy_coverage_errors(policy)):
        raise SystemExit("Invalid or missing official runtime policy")
    archive = None
    if os.getenv("RELCHECK_LOCAL_VM") == "4cpu-10g" and a.agent_version == LOCAL_CLI_VERSION:
        archive = harness.parent / "runtime/downloads" / f"codex-{LOCAL_CLI_VERSION}-linux-x64.tgz"
        if a.plan and not resume:
            with archive.open("rb") as package:
                _check_cli(package)
    if a.plan:
        print(json.dumps({"trial": str(trial), "resume": resume, "profile": profile,
                          "milestones": "full", "selected_ids": ids, "docker_checked": False}))
        return
    if run_all.is_trial_completed(trial):
        print(f"Already complete: {trial}")
        return

    # Keep the launcher's image choice, runtime-policy identity and resume logic.
    # Use the foreground worker so the caller can account for the entire trial.
    cmd, _ = run_all.build_cmd(
        repo, "codex", a.model, a.timeout, a.trial_name, a.effort, a.agent_version,
        force=False, runtime_policy=policy, skip_testbed_copy=True,
    )
    # The upstream resume branch returns early before forwarding this flag.
    if resume and "--skip-testbed-copy" not in cmd:
        cmd.append("--skip-testbed-copy")
    env = run_all.runtime_policy_subprocess_env(policy, os.environ)
    for key in os.environ.keys() - env.keys():
        del os.environ[key]
    os.environ.update(env)
    from harness.e2e.agents.codex import CodexFramework
    login = a.use_host_login and not os.getenv("UNIFIED_API_KEY")
    if login:
        endpoint = os.environ.get("DOCKER_HOST") or subprocess.check_output(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], text=True)
        if not endpoint.startswith("unix:///") or os.environ.get("DOCKER_CONTEXT"):
            raise SystemExit("Host login requires a local Unix Docker socket without context overrides")
    private_vm = os.getenv("RELCHECK_LOCAL_VM") == "4cpu-10g"
    if private_vm:
        from harness.e2e import orchestrator
        _mac_runtime(orchestrator, archive, proxy=login)
    _limit_credentials(run_e2e, CodexFramework, login, private_vm=private_vm)
    if payload:
        _treatment(run_e2e, payload)
    if not resume:
        # Write only once the upstream worker owns the trial lock and directory.
        run = run_e2e.E2ETrialRunner.run

        def start(self):
            with record.open("x", encoding="utf-8") as stream:
                json.dump(profile, stream, indent=2)
            try:
                return run(self)
            except Exception as exc:
                if not (trial / "evaluation/summary.json").exists():
                    failure = _setup_error(exc)
                    (trial / "relcheck-setup-error.json").write_text(json.dumps(failure, indent=2))
                    print(f"初始化未完成，错误分类 {failure['reason']}", file=sys.stderr)
                raise

        run_e2e.E2ETrialRunner.run = start
    sys.argv = cmd[2:]
    run_e2e.main()


if __name__ == "__main__":
    main()
