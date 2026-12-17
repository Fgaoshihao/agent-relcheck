"""One low-load SlopCodeBench pair on the local benchmark VM.

The solver only receives the current spec, public assets and its previous workspace.
The evaluator only receives the submission and the upstream tests. No host mounts.
"""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import subprocess as sp
import tarfile
import time

from evaluation.swe_milestone import adapter, mac_network
from . import from_001
from .grade import ENTRIES
from .report import CHECKPOINTS as STEPS, adoption, write_report

PROJECT = Path(__file__).resolve().parents[2]
BASE = PROJECT.parent / ".relcheck-scb"
PROBLEM = BASE / "problems/file_backup"
SNI = PROJECT.parent / ".relcheck-milestone/SWE-Milestone/harness/e2e/sni_tunnel.py"
MODEL = "gpt-6-luna"
TIMEOUT = 18000
CPUS = "0.50"
HOME = "/home/agent"
PATH = "/opt/venv/bin:/usr/local/bin:/usr/bin:/bin"
SOLVER = "rcscb:solver"
GRADER = "rcscb:ready"
CWD = "/workspace"
TOOL = adapter._payload()
CONFIG = {
    "problem": "file_backup", "language": "Python", "model": MODEL, "effort": "medium",
    "agent": "codex-cli 0.177.4", "cpu_limit": CPUS, "timeout_per_checkpoint": TIMEOUT,
    "problems": "9cd9ca3a51c3d3e2a99d2488a25baf73a2204451",
    "runner": "de70a479acce7b565d2d0c772f48d7c881c15510",
    "relcheck_sha256": adapter._tool_digest(TOOL),
    "fresh_context": True, "order": ["relcheck", "baseline"],
    "scoring": "unmodified upstream pytest suites via local adapter",
}
# Same tool guidance in each fresh treatment invocation. No task-specific hints.
CONTEXT = ("\n\nWork in /workspace. Python 3.12 is active in .venv. The environment is offline. "
           "Local packages include PyYAML and pytest. Keep all project files in /workspace. "
           "Do not access credentials, private system files or external resources.")

REQUIRED = (
    "\nEach checkpoint requires a real REVIEW. Keep .relcheck. Reuse a relevant question "
    "or create one between existing symbols (automatic ID). After edits run "
    "`relcheck check --review` (add graph:ID if multiple). Test the premise with a small "
    "example through the affected interface. Check prior behavior too. No process report."
)


@dataclass(frozen=True)
class Treatment:
    payload: bytes
    hint: str
    required: str


LOCAL = Treatment(TOOL, adapter.HINT, REQUIRED)


def guided_001():
    return Treatment(from_001.payload(BASE), from_001.HINT, from_001.REQUIRED)


def treatment_hint(required=False, treatment=LOCAL):
    """Give the solver its configured container path, including in fresh sessions."""
    return treatment.hint.replace("$HOME/", HOME + "/") + (treatment.required if required else "")


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    tmp.replace(path)


def docker(*args, timeout=120, **kw):
    kw.setdefault("stdout", sp.PIPE)
    kw.setdefault("stderr", sp.PIPE)
    return sp.run(["docker", *map(str, args)], check=True, timeout=timeout, **kw).stdout


def inside(container, *args, **kw):
    return docker("exec", "-i", "--user", "10001:10001", container, *args, **kw)


@contextmanager
def box(name, image, *extra):
    docker("run", "-d", "--pull", "never", "--name", name, "--cpus", CPUS,
           "--memory", "1800m", "--memory-swap", "1800m", "--pids-limit", "220",
           "--security-opt=no-new-privileges", "--cap-drop=ALL", "--init",
           "--workdir", CWD, "--env", f"HOME={HOME}", "--env", f"PATH={PATH}",
           "--env", "PIP_NO_INDEX=1", "--env", "PIP_FIND_LINKS=/opt/wheels",
           "--env", "PIP_DISABLE_PIP_VERSION_CHECK=1", "--env", "UV_OFFLINE=1",
           "--env", "PYTHONDONTWRITEBYTECODE=1", "--env", "TZ=UTC",
           *extra, image, "sleep", str(TIMEOUT + 600))
    try:
        yield name
    finally:
        docker("rm", "-f", name, timeout=45)


@contextmanager
def pinned(prefix):
    net = prefix + "-internal"
    docker("network", "create", "--internal", net)
    try:
        with box(prefix + "-route", "rcscb:python", "--network", "bridge") as side:
            docker("network", "connect", net, side)
            docker("cp", SNI, side + ":/sni_tunnel.py")
            docker("exec", "-d", side, "/usr/local/bin/python", "-I", "-c", mac_network._SIDECAR)
            ip = json.loads(docker("inspect", side))[0]["NetworkSettings"]["Networks"][net]["IPAddress"]
            time.sleep(0.6)
            yield net, ip
    finally:
        docker("network", "rm", net)


def prompt(n, tool, problem=PROBLEM, required=False, *, treatment=LOCAL):
    src = (problem / f"checkpoint_{n}.md").read_text().strip()
    entry = ENTRIES[problem.name] + ".py"
    src = src.replace("%%%ENTRYPOINT:entry_file%%%", entry)
    src = src.replace("%%%ENTRYPOINT:entry_command%%%", "python " + entry)
    template = (BASE / "runner/configs/prompts/just-solve.jinja").read_text().splitlines()
    assert "%%%" not in src and template[-1] == "{{ spec.strip() }}"
    assert template[1].startswith("{% if not is_continuation")
    body = "\n".join([template[0], template[2 if n == 1 else 4], "", "Your task is:", src])
    guidance = treatment_hint(required, treatment) if tool else ""
    return (body + CONTEXT + guidance).encode()


def add_files(container, source, target="."):
    with io.BytesIO() as buf:
        with tarfile.open(mode="w", fileobj=buf) as archive:
            archive.add(source, arcname=target)
        inside(container, "tar", "-xf", "-", "--no-same-owner", input=buf.getvalue())


def restore(container, path):
    with path.open("rb") as f:
        inside(container, "tar", "-xf", "-", "--no-same-owner", stdin=f)


def snapshot(container, path, problem=PROBLEM):
    exclude = ["--exclude=./files"] if problem.name == "file_backup" else []
    with path.open("xb") as f:
        inside(container, "tar", "-cf", "-", "--exclude=./.venv", *exclude,
               "--exclude=./.agents", "--exclude=__pycache__", "--exclude=.pytest_cache",
               ".", stdout=f)


def setup_solver(c, previous, tool, problem=PROBLEM, *, treatment=LOCAL):
    if previous:
        restore(c, previous)
    else:
        inside(c, "git", "init", "-q")
    inside(c, "ln", "-s", "/opt/venv", ".venv")
    if problem.name == "file_backup":
        add_files(c, problem / "files", "files")
    elif not previous:
        inside(c, "sh", "-ec", 'test -z "$(git ls-files --others --exclude=.venv)"')
    if tool:
        inside(c, "python", "-I", "-c", adapter._INSTALL, input=treatment.payload)
    inside(c, "python", "-I", "-c", "import yaml, pytest, zoneinfo; zoneinfo.ZoneInfo('UTC')")
    if inside(c, "codex", "--version").decode().strip() != CONFIG["agent"]:
        raise RuntimeError("wrong CLI")
    if previous:
        # Refresh only requirements from the local cache. No network-based installs.
        inside(c, "sh", "-c", "if test -f requirements.txt; then python -m pip install --only-binary=:all: --no-index --find-links=/opt/wheels -r requirements.txt; fi")


@contextmanager
def solver(name, route, previous, tool, problem=PROBLEM, *, treatment=LOCAL):
    network, ip = route
    with box(name, SOLVER, "--network", network, "--dns", "127.0.0.1",
             "--add-host", f"chatgpt.com:{ip}", "--user", "10001:10001",
             "--tmpfs", "/home/agent/.codex:rw,uid=10001,gid=10001,mode=0700,size=256m",
             "-e", "VIRTUAL_ENV=/opt/venv", "-e", "CODEX_HOME=/home/agent/.codex") as c:
        setup_solver(c, previous, tool, problem, treatment=treatment)
        for attempt in range(3):
            try:
                result = inside(c, "python", "-I", "-c", mac_network._PROBE, ip, timeout=25)
                if result.strip() not in (b"401", b"200"):
                    raise RuntimeError("model route")
                break
            except sp.CalledProcessError:
                if attempt == 2:
                    raise
                time.sleep(2)
        yield c


def authenticate(c):
    # Temporary in-memory file on the solver, never in the image, task or report.
    with (Path.home() / ".codex/auth.json").open("rb") as src:
        inside(c, "sh", "-ec", 'umask 077; cat > "$CODEX_HOME/auth.json"', stdin=src)
    inside(c, "codex", "login", "status", timeout=20)


def network_check(prefix, problem=PROBLEM, *, treatment=LOCAL):
    with pinned(prefix) as route:
        with solver(prefix + "-probe", route, None, True, problem, treatment=treatment) as c:
            inside(c, "sh", "-ec", 'test -s .agents/skills/relcheck/SKILL.md; test ! -e .relcheck; '
                   '"$HOME/.relcheck-tool/bin/relcheck" --help >/dev/null; '
                   'test ! -e /opt/problem/tests; test ! -e tests; test ! -e solutions; git status --porcelain')
            if problem.name == "file_backup":
                inside(c, "test", "-f", "files/M.py")
            else:
                inside(c, "python", "-I", "-c", "import sqlite3; sqlite3.connect(':memory:').close()")
            authenticate(c)
            log("OK model endpoint, limited egress, login status, Python, Codex, CLI and assets")
            inside(c, "sh", "-ec", 'mkdir .relcheck; echo probe >.relcheck/probe')
            with (BASE / "preflight" / (prefix + ".tar")).open("xb") as out:
                inside(c, "tar", "-cf", "-", ".relcheck", ".git", stdout=out)
        with solver(prefix + "-next", route, BASE / "preflight" / (prefix + ".tar"), False, problem) as c:
            inside(c, "sh", "-ec", 'test -f .relcheck/probe; test ! -e "$CODEX_HOME/auth.json"; '
                   'test ! -e .agents; test ! -e "$CODEX_HOME/sessions"; git status --porcelain')
            log("OK workspace persists, fresh conversation, baseline isolated")


# Read aggregate counters only. Some Codex versions repeat their cumulative event.
NATIVE = """
import json,os,pathlib
files=list((pathlib.Path(os.environ['CODEX_HOME'])/'sessions').rglob('rollout-*.jsonl'))
out={}
if len(files)==1:
    last=None
    calls=0
    with files[0].open() as stream:
        for line in stream:
            try: r=json.loads(line)
            except ValueError: continue
            p=r.get('payload') or {}
            if r.get('type')=='event_msg' and p.get('type')=='token_count':
                current=(p.get('info') or {}).get('total_token_usage')
                if current and current!=last: last=current; calls+=1
    if last:
        out={k:last.get(k) for k in ('input_tokens','cached_input_tokens','output_tokens','reasoning_output_tokens','total_tokens')}
        out['model_calls']=calls
print(json.dumps(out))
"""


def preflight(problem):
    path = BASE / "preflight"
    return path if problem.name == "file_backup" else path / problem.name


def grade(name, directory, step, reference=False, problem=PROBLEM):
    with box(name, GRADER, "--user", "10001:10001", "--network", "none") as c:
        docker("cp", Path(__file__).with_name("grade.py"), c + ":/opt/grade.py")
        for f in ["tests", "config.yaml"] + (["files"] if problem.name == "file_backup" else []):
            docker("cp", problem / f, c + ":/opt/problem/" + f)
        if reference:
            add_files(c, problem / f"solutions/checkpoint_{step}")
        else:
            restore(c, directory / "snapshot.tar")
            inside(c, "sh", "-ec", "if test -f requirements.txt; then python -m pip install "
                   "--only-binary=:all: --no-index --find-links=/opt/wheels -r requirements.txt; fi")
        proc = docker("exec", "--user", "10001:10001", c, "python", "-I", "-B",
                      "/opt/grade.py", "--problem", "/opt/problem", "--workspace", CWD,
                      "--checkpoint", step, timeout=2100)
        result = json.loads(proc)
    if result.get("status") != "graded" or not result["total"]["total"]:
        raise RuntimeError("inconsistent scoring environment")
    if reference and not result["strict"]:
        raise RuntimeError(f"reference {step} failed: {result['total']}")
    if not reference:
        expected = json.loads((preflight(problem) / str(step) / "reference.json").read_text())
        cases = result["case_ids"]
        if sorted(cases["passed"] + cases["failed"]) != expected["case_ids"]["passed"]:
            raise RuntimeError("case identities differ from validated reference")
    save(directory / ("reference.json" if reference else "grade.json"), result)
    log(f"{directory.name} verified {result['total']['passed']}/{result['total']['total']}")


def validate(problem=PROBLEM, *, treatment=LOCAL):
    prefix = "rcscb-" + secrets.token_hex(4)
    preflight(problem).mkdir(exist_ok=True, parents=True)
    network_check(prefix, problem, treatment=treatment)
    for i in range(1, STEPS[problem.name] + 1):
        prompt(i, False, problem)
        ref = preflight(problem) / str(i)
        ref.mkdir(exist_ok=True)
        grade(prefix + "-ref", ref, i, True, problem)


def execute(c, directory, n, tool, *, instructions=None, steps=4, problem=PROBLEM):
    authenticate(c)
    if tool:
        inside(c, "touch", adapter.EVENTS)
    started = time.monotonic()
    # The unprivileged process runs in Docker with no mounts, no capabilities,
    # and only a pinned TLS sidecar. All paths here are container-local.
    cmd = ["docker", "exec", "-i", "--user", "10001:10001", c,
           "codex", "exec", "--json", "--skip-git-repo-check",
           "--sandbox", "danger-full-access", "--model", MODEL,
           "-c", 'model_reasoning_effort="medium"', "-c", 'web_search="disabled"', "-"]
    log(f"start {directory.parent.name} {n}/{steps}")
    with (directory / "agent.jsonl").open("xb") as stdout, (directory / "stderr.log").open("xb") as stderr:
        try:
            request = prompt(n, tool, problem) if instructions is None else instructions
            proc = sp.run(cmd, input=request, stdout=stdout, stderr=stderr, timeout=TIMEOUT)
            code = proc.returncode
        except sp.TimeoutExpired:
            code = 124
    run = dict(exit_code=code, elapsed_seconds=round(time.monotonic()-started, 3))
    if tool:
        events = inside(c, "cat", adapter.EVENTS)
        (directory / "events.jsonl").write_bytes(events)
    run.update(json.loads(inside(c, "python", "-I", "-c", NATIVE)))
    save(directory / "run.json", run)
    if code:
        raise RuntimeError(f"solver exit {code}")
    snapshot(c, directory / "snapshot.tar", problem)
    log(f"end {directory.parent.name} {n}/{steps} after {run['elapsed_seconds']}s")


def review_evidence(directory):
    """Check the solver's own submission and telemetry before grading, without a model."""
    with tarfile.open(directory / "snapshot.tar") as tar:
        try:
            member = tar.getmember("./.relcheck/graph.json")
        except KeyError:
            return None
        if not member.isfile() or member.size > 8_000_000:
            return None
        graph = json.load(tar.extractfile(member))
        files = {f.name.removeprefix("./") for f in tar if f.isfile()}
    sections = {s["id"] for s in graph["sections"] if s["file"] in files}
    live = {"graph:" + e["id"] for e in graph["edges"]
            if e["from"] in sections and e["to"] in sections and e["from"] != e["to"]
            and e["check"]["type"] == "review" and e["check"]["spec"].strip()}
    checked = False
    changed, requested = set(), set()
    for line in (directory / "events.jsonl").read_bytes().splitlines():
        event = json.loads(line)
        if event.get("exit_code") != 0 or event.get("mode") != "worktree":
            continue
        if event["action"] == "check":
            checked = True
        if not checked or event["action"] not in ("check", "verify"):
            continue
        for result in event.get("results", []):
            if result.get("review") and result["id"] in live and result["status"] == "warn":
                bucket = changed if result.get("section_changed") else requested
                bucket.add(result["id"])
    if changed or requested:
        return dict(changed=len(changed), requested=len(requested), distinct=len(changed | requested))
    return None


def run_arm(root, arm, problem=PROBLEM, required=False, *, treatment=LOCAL):
    tool = arm == "relcheck"
    prefix = "rcscb-" + secrets.token_hex(4)
    previous = None
    for n in range(1, STEPS[problem.name] + 1):
        directory = root / arm / str(n)
        directory.mkdir(exist_ok=True, parents=True)
        snapshot_path = directory / "snapshot.tar"
        if not (directory / "run.json").exists():
            if (directory / "agent.jsonl").exists():
                raise RuntimeError("partial run requires review before retry")
            with pinned(prefix) as route:
                with solver(prefix + "-work", route, previous, tool, problem, treatment=treatment) as c:
                    execute(c, directory, n, tool, steps=STEPS[problem.name], problem=problem,
                            instructions=prompt(n, tool, problem, required, treatment=treatment))
        if json.loads((directory / "run.json").read_text())["exit_code"] or not snapshot_path.is_file():
            raise RuntimeError("no completed submission")
        previous = snapshot_path
        if required and tool:
            evidence = review_evidence(directory)
            if not evidence:
                raise RuntimeError("required review missing: preserving submission and stopping before grading")
            save(directory / "review.json", evidence)
            log(f"observed reviews {evidence}")
        if not (directory / "grade.json").exists():
            grade(prefix + "-judge", directory, n, problem=problem)
        write_report(root)


def manifest(problem=PROBLEM, required=False, *, treatment=LOCAL):
    sources = [Path(__file__), Path(__file__).with_name("grade.py"),
               BASE / "runner/configs/prompts/just-solve.jinja", problem / "config.yaml",
               *sorted(problem.glob("checkpoint_*.md")), *sorted((problem / "tests").rglob("*")),
               *sorted((problem / "files").rglob("*"))]
    digest = hashlib.sha256()
    for path in sources:
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(path.name.encode() + hashlib.sha256(path.read_bytes()).digest())
    images = [docker("image", "inspect", "--format", "{{.Id}}", i).decode().strip()
              for i in [SOLVER, GRADER]]
    return dict(CONFIG, problem=problem.name, checkpoints=STEPS[problem.name],
                relcheck_sha256=adapter._tool_digest(treatment.payload, treatment.hint),
                required_review=required,
                treatment_prompt_sha256=hashlib.sha256(treatment_hint(required, treatment).encode()).hexdigest(),
                image_ids=images, driver_and_tasks_sha256=digest.hexdigest())


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", action="store_true", help="Use the real Codex login for this one pair.")
    p.add_argument("--problem", choices=sorted(STEPS), default="file_backup")
    p.add_argument("--from-001", action="store_true",
                   help="Use the pinned first CLI and revised design guidance.")
    p.add_argument("--require-review", action="store_true",
                   help="Separate treatment requiring a concrete review in each submission.")
    p.add_argument("--relcheck-only", action="store_true",
                   help="Run one new treatment only, leaving historical control data separate.")
    p.add_argument("--name")
    args = p.parse_args()
    problem = BASE / "problems" / args.problem
    treatment = guided_001() if args.from_001 else LOCAL
    suffix = "_required_001" if args.require_review else "_001"
    if args.from_001:
        suffix = "_from001" + suffix
    args.name = args.name or args.problem + ("_relcheck" if args.relcheck_only else "") + suffix
    if not args.name.replace("_", "").isalnum():
        p.error("invalid trial name")
    root = BASE / "runs" / args.name
    with (BASE / "pilot.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cfg = manifest(problem, args.require_review, treatment=treatment)
        if args.from_001:
            cfg["base_archive_sha256"] = from_001.FROZEN_SHA256
        if args.relcheck_only:
            cfg["order"] = ["relcheck"]
        validated = preflight(problem) / ("required.json" if args.require_review else "validated.json")
        if args.relcheck_only:
            validated = validated.with_name("relcheck-only-" + validated.name)
        if args.from_001:
            validated = validated.with_name("from001-" + validated.name)
        if not args.run:
            validate(problem, treatment=treatment)
            save(validated, cfg)
            return
        if cfg != json.loads(validated.read_text()):
            raise RuntimeError("rerun preflight after changes")
        root.mkdir(parents=True, exist_ok=True)
        metadata = root / "manifest.json"
        if metadata.exists() and json.loads(metadata.read_text()) != cfg:
            raise RuntimeError("do not mix trial settings")
        save(metadata, cfg)
        try:
            run_arm(root, "relcheck", problem, args.require_review, treatment=treatment)
            usage = adoption(root)
            log("adoption " + usage)
            if args.relcheck_only:
                log("relcheck-only trial complete")
            elif usage == "used":
                run_arm(root, "baseline", problem)
            else:
                log("baseline held: no confirmed substantive use")
        finally:
            write_report(root)


if __name__ == "__main__":
    main()
