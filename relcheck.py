"""Check contracts between Git-tracked files and named fragments."""
import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile


GRAPH = "relcheck.json"
ANCHOR = re.compile(
    r"\s*(?:#|//|<!--)\s*relcheck:(begin|end) ([\w.-]+)\s*(?:-->)?\s*"
)
CHECK_TIMEOUT = 30


def git(root, *args, env=None, allow_missing=False):
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, env=env
    )
    if result.returncode:
        if allow_missing and result.returncode == 1:
            return None
        raise ValueError(result.stderr.decode("utf-8", "replace").strip() or "Git failed")
    return result.stdout


def paths(raw):
    return {os.fsdecode(name) for name in raw.split(b"\0") if name}


def relative(value):
    if not isinstance(value, str) or any(
        part in ("", ".", "..") or part.casefold() == ".git"
        for part in value.split("/")
    ) or any(char in value for char in "\\:\0"):
        raise ValueError(f"invalid repository path: {value!r}")
    return value


def local_file(root, name):
    path = root / name
    if not path.resolve().is_relative_to(root) or not path.is_file():
        raise ValueError(f"{name}: expected a file inside the repository")
    return path


@dataclass(frozen=True)
class Endpoint:
    path: str
    anchor: str | None

    @classmethod
    def parse(cls, value):
        if not isinstance(value, str):
            raise ValueError("endpoint must be a string")
        name, marker, anchor = value.partition("#")
        if marker and not re.fullmatch(r"[\w.-]+", anchor):
            raise ValueError(f"invalid anchor: {value!r}")
        return cls(relative(name), anchor if marker else None)

    def __str__(self):
        return f"{self.path}#{self.anchor}" if self.anchor else self.path

    def content(self, raw):
        if not self.anchor:
            return raw
        lines = raw.decode("utf-8").splitlines()
        starts, ends = [], []
        for index, line in enumerate(lines):
            match = ANCHOR.fullmatch(line)
            if match and match[2] == self.anchor:
                (starts if match[1] == "begin" else ends).append(index)
        if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
            raise ValueError(f"{self}: expected one ordered begin/end marker pair")
        return lines[starts[0] + 1 : ends[0]]


@dataclass(frozen=True)
class Edge:
    id: str
    endpoints: tuple[Endpoint, Endpoint]
    check: str
    args: tuple[str, ...]
    watch: tuple[str, ...]

    @classmethod
    def parse(cls, item):
        if not isinstance(item, dict) or set(item) - {"id", "from", "to", "check", "args", "watch"}:
            raise ValueError("each edge needs id, from, to, check, and optionally args and watch")
        name = item.get("id")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("edge id must be a nonempty string")
        args = item.get("args", [])
        watch = item.get("watch", [])
        if not all(isinstance(values, list) and all(isinstance(v, str) for v in values)
                   for values in (args, watch)):
            raise ValueError(f"{name}: args and watch must be arrays of strings")
        return cls(
            name, (Endpoint.parse(item.get("from")), Endpoint.parse(item.get("to"))),
            relative(item.get("check")), tuple(args), tuple(map(relative, watch)),
        )


def read_graph(root):
    data = json.loads(local_file(root, GRAPH).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("edges"), list):
        raise ValueError(f"{GRAPH}: expected version 1 and an edges array")
    edges = [Edge.parse(item) for item in data["edges"]]
    if len({edge.id for edge in edges}) != len(edges):
        raise ValueError(f"{GRAPH}: duplicate edge IDs")
    return data, edges


def create(root, args):
    item = {"id": args.id, "from": args.source, "to": args.target, "check": args.check}
    if args.arg:
        item["args"] = args.arg
    if args.watch:
        item["watch"] = args.watch
    edge = Edge.parse(item)
    for endpoint in edge.endpoints:
        endpoint.content(local_file(root, endpoint.path).read_bytes())
    for name in (edge.check, *edge.watch):
        local_file(root, name)
    graph = root / GRAPH
    pending = graph.with_suffix(".json.lock")
    try:
        handle = pending.open("x", encoding="utf-8")
    except FileExistsError:
        raise ValueError(f"{pending.name} already exists; another create may be in progress") from None
    try:
        with handle:
            data, edges = read_graph(root) if graph.exists() else ({"version": 1, "edges": []}, [])
            if any(existing.id == edge.id for existing in edges):
                raise ValueError(f"edge already exists: {edge.id}")
            data["edges"].append(item)
            handle.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        pending.replace(graph)
    except BaseException:
        pending.unlink(missing_ok=True)
        raise
    print(f"Added {edge.id} to {GRAPH}")


def affected(repo, base, root, edge, changed):
    if changed.intersection((GRAPH, edge.check, *edge.watch)):
        return True
    for endpoint in edge.endpoints:
        if endpoint.path not in changed:
            continue
        if not endpoint.anchor or base is None:
            return True
        try:
            old = git(repo, "show", f"{base}:{endpoint.path}")
            current = local_file(root, endpoint.path).read_bytes()
            if endpoint.content(old) != endpoint.content(current):
                return True
        except (OSError, ValueError):
            # Missing files or invalid markers must reach validation.
            return True
    return False


@dataclass
class Result:
    id: str
    endpoints: list[str]
    status: str
    expected: object = None
    actual: object = None
    detail: str = ""


def verify(root, edge, env):
    result = Result(edge.id, list(map(str, edge.endpoints)), "error")
    try:
        for endpoint in edge.endpoints:
            endpoint.content(local_file(root, endpoint.path).read_bytes())
        for name in edge.watch:
            local_file(root, name)
        script = local_file(root, edge.check)
        process = subprocess.run(
            [sys.executable, "-B", "-E", "-X", "utf8", str(script), *edge.args], cwd=root,
            env=env, capture_output=True,
            encoding="utf-8", errors="replace", timeout=CHECK_TIMEOUT,
        )
        if process.returncode:
            result.detail = (process.stderr.strip() or process.stdout.strip()
                             or f"check exited with status {process.returncode}")
            return result
        evidence = json.loads(process.stdout)
        if not isinstance(evidence, dict) or not {"expected", "actual"} <= evidence.keys():
            raise ValueError("check output must be a JSON object with expected and actual")
        result.expected, result.actual = evidence["expected"], evidence["actual"]
        expected = json.dumps(result.expected, sort_keys=True)
        actual = json.dumps(result.actual, sort_keys=True)
        result.status = "passed" if expected == actual else "failed"
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        result.detail = str(error)
    return result


def report(results, output_json):
    if output_json:
        print(json.dumps({"results": [asdict(result) for result in results]}, ensure_ascii=False))
    elif not results:
        print("No affected relationships.")
    else:
        for result in results:
            print(f"[{result.status.upper()}] {result.id} ({' -> '.join(result.endpoints)})")
            if result.detail:
                print(f"  {result.detail}")
            else:
                print(f"  expected: {json.dumps(result.expected, ensure_ascii=False)}")
                print(f"  actual:   {json.dumps(result.actual, ensure_ascii=False)}")
    if any(result.status == "error" for result in results):
        return 2
    return int(any(result.status == "failed" for result in results))


def run_checks(repo, args):
    head = git(repo, "rev-parse", "--verify", "-q", "HEAD^{tree}", allow_missing=True)
    base = head.decode().strip() if head else None
    git_vars = set(git(repo, "rev-parse", "--local-env-vars").decode().split())
    env = {key: value for key, value in os.environ.items() if key not in git_vars}

    def evaluate(root, changed):
        _, edges = read_graph(root)
        results = [
            verify(root, edge, env) for edge in edges
            if args.all or affected(repo, base, root, edge, changed)
        ]
        return report(results, args.json)

    if args.staged:
        tree = git(repo, "write-tree").decode().strip()
        if base is None:
            changed = paths(git(repo, "ls-tree", "-r", "--name-only", "-z", tree))
        else:
            changed = paths(git(repo, "diff", "--name-only", "--no-renames", "-z", base, tree, "--"))
        with tempfile.TemporaryDirectory(prefix="relcheck-") as tmp:
            snapshot = Path(tmp).resolve() / "snapshot"
            snapshot.mkdir()
            snapshot_env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp).resolve() / "index")}
            git(repo, "read-tree", tree, env=snapshot_env)
            git(repo, "checkout-index", "--all", f"--prefix={snapshot.as_posix()}/", env=snapshot_env)
            return evaluate(snapshot, changed)

    changed = paths(git(repo, "ls-files", "--others", "--exclude-standard", "-z"))
    if base is None:
        changed.update(paths(git(repo, "ls-files", "--cached", "-z")))
    else:
        changed.update(paths(git(repo, "diff", "--name-only", "--no-renames", "-z", base, "--")))
    return evaluate(repo, changed)


def install_hook(repo):
    custom = git(repo, "config", "--get", "core.hooksPath", allow_missing=True)
    if custom is not None:
        raise ValueError("core.hooksPath is configured; add the relcheck invocation to your hook")
    hook = Path(os.fsdecode(git(repo, "rev-parse", "--git-path", "hooks/pre-commit").rstrip(b"\r\n")))
    hook = repo / hook
    if hook.is_symlink():
        raise ValueError(f"existing hook at {hook}; add the relcheck invocation to it")
    command = shlex.join([Path(sys.executable).as_posix(), Path(__file__).resolve().as_posix(),
                          "check", "--staged"])
    script = f"#!/bin/sh\nexec {command}\n".encode("utf-8")
    hook.parent.mkdir(parents=True, exist_ok=True)
    try:
        with hook.open("xb") as handle:
            handle.write(script)
    except FileExistsError:
        if hook.read_bytes() != script:
            raise ValueError(f"existing hook at {hook}; add the relcheck invocation to it") from None
    hook.chmod(hook.stat().st_mode | 0o111)
    print(f"Installed {hook}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="run checks against the working tree or staged snapshot")
    check.add_argument("--staged", action="store_true")
    check.add_argument("--all", action="store_true")
    check.add_argument("--json", action="store_true")
    add = commands.add_parser("create", help="register an edge")
    add.add_argument("id")
    add.add_argument("source", metavar="FROM")
    add.add_argument("target", metavar="TO")
    add.add_argument("--check", required=True, metavar="SCRIPT")
    add.add_argument("--arg", action="append", default=[])
    add.add_argument("--watch", action="append", default=[])
    commands.add_parser("install-hook", help="install a Git pre-commit hook")
    args = parser.parse_args()
    try:
        repo = Path(os.fsdecode(git(Path.cwd(), "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve()
        if args.command == "check":
            return run_checks(repo, args)
        if args.command == "create":
            create(repo, args)
        else:
            install_hook(repo)
    except (OSError, ValueError) as error:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(error), "results": []}, ensure_ascii=False))
        else:
            print(f"relcheck: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
