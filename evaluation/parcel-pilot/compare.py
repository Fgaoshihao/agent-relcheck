"""Compare four ways to check the frozen Parcel fixture. No solver or network."""
import ast
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from relcheck.engine import Engine
from .latency import CASES
from .replay import FAULTS, HERE, prepare

METHODS = ("suite", "all", "file", "section")


def mutations(path, text):
    """Apply each operator at every eligible AST site, one edit per copy."""
    raw = text.encode()
    lines = raw.splitlines(keepends=True)
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            target, kind, value = node, "increment", str(node.value + 1)
        elif isinstance(node, (ast.If, ast.IfExp)):
            target, kind = node.test, "negate"
            value = "not (" + ast.get_source_segment(text, target) + ")"
        elif isinstance(node, ast.Return) and node.value is not None:
            target, kind, value = node.value, "return", "None"
        else:
            continue
        start = sum(map(len, lines[:target.lineno - 1])) + target.col_offset
        end = sum(map(len, lines[:target.end_lineno - 1])) + target.end_col_offset
        edited = (raw[:start] + value.encode() + raw[end:]).decode()
        compile(edited, path, "exec")
        yield f"{kind}@{target.lineno}:{target.col_offset}", edited


def cases(snapshot):
    for group, changes in (("prior_faults", FAULTS), ("controls", CASES)):
        for name, path, old, new, *_ in changes:
            if snapshot[path].count(old) != 1:
                raise ValueError(name)
            yield group, name, path, snapshot[path].replace(old, new)
    for path, text in sorted(snapshot.items()):
        if path.startswith("parcel/") and path.endswith(".py"):
            for name, edited in mutations(path, text):
                yield "mutants", name, path, edited


# Subtests can produce several failures for one method. Count its parent once.
SUITE = """
import json, unittest
cases = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
result = unittest.TestResult()
cases.run(result)
failed = {getattr(test, "test_case", test).id() for test, _ in result.failures + result.errors}
print(json.dumps(dict(tests=result.testsRun, failed=sorted(failed), skipped=len(result.skipped))))
"""


def suite(root):
    proc = subprocess.run(
        [sys.executable, "-B", "-c", SUITE], check=True,
        cwd=root, capture_output=True, timeout=20, text=True,
    )
    row = json.loads(proc.stdout)
    if row.pop("skipped") or row["tests"] != 7:
        raise RuntimeError(f"incomplete unittest run: {row}")
    return row


def graph(root, mode, file_ids, tests):
    engine = Engine(root)
    if mode == "file":
        result = engine.check(select=file_ids)
    else:
        result = engine.check(force=mode == "all")
    statuses = {row.edge_id: row.status.value for row in result.results}
    if (set(statuses.values()) - {"pass", "fail"} or result.exit_code > 1
            or (mode == "all" and set(statuses) != set(tests))
            or (mode == "file" and set(statuses) != file_ids)):
        raise RuntimeError(f"incomplete {mode} verification: {statuses}")
    return {"tests": sum(len(tests[e]) for e in statuses), "edges": sorted(statuses),
            "failed": sorted(e for e, status in statuses.items() if status == "fail")}


def compare(base, case, index, files, tests):
    group, name, path, edited = case
    runs = {}
    file_ids = {edge for edge, paths in files.items() if path in paths}
    for n in range(len(METHODS)):
        shift = (index + n) % len(METHODS)
        for mode in METHODS[shift:] + METHODS[:shift]:
            # check() advances fingerprints, so isolate every strategy and repetition.
            with TemporaryDirectory(dir=base.parent) as tmp:
                work = Path(tmp) / "project"
                shutil.copytree(base, work)
                (work / path).write_text(edited, encoding="utf-8")
                start = perf_counter()
                result = suite(work) if mode == "suite" else graph(work, mode, file_ids, tests)
                ms = (perf_counter() - start) * 1000
            row = runs.setdefault(mode, {**result, "ms": []})
            if any(row[k] != v for k, v in result.items()):
                raise RuntimeError(f"unstable results for {case[:3]}: {mode}")
            row["ms"].append(round(ms, 3))
    # Check each observed failure against the same tests in plain unittest.
    failures = set(runs["suite"]["failed"])
    for mode in METHODS[1:]:
        row = runs[mode]
        if row["failed"] != sorted(e for e in row["edges"] if tests[e] & failures):
            raise RuntimeError(f"unexpected test outcome on {case[:3]}: {mode}")
    return {"group": group, "case": name, "path": path, "runs": runs}


def summarize(rows):
    summary = {}
    for mode in METHODS:
        results = [r["runs"][mode] for r in rows]
        summary[mode] = {
            "flagged": sum(bool(x["failed"]) for x in results),
            "edge_runs": None if mode == "suite" else sum(len(x["edges"]) for x in results),
            "tests_run": sum(x["tests"] for x in results),
            "median_ms": round(median(median(x["ms"]) for x in results), 3),
            "different_from_all": sum(bool(x["failed"]) != bool(r["runs"]["all"]["failed"])
                                      for x, r in zip(results, rows)),
        }
    return {"cases": len(rows), "methods": summary}


def run():
    snapshot = json.loads((HERE / "snapshot.json").read_text(encoding="utf-8"))
    edges = json.loads((HERE / "observations.json").read_text(encoding="utf-8"))["final_relations"]
    files, tests = {}, {}
    for edge in edges:
        key = edge["id"].removeprefix("graph:")
        argv = shlex.split(edge["check"])
        if edge["watch"] or argv[:3] != ["python3", "-m", "unittest"] or len(argv) < 4:
            raise ValueError("expected the original Parcel test commands")
        files[key] = {edge[k].split(":")[0] for k in ("source", "target")}
        tests[key] = set(argv[3:])
    with TemporaryDirectory(prefix="parcel-compare-") as folder:
        base = Path(folder) / "base"
        base.mkdir()
        prepare(base)
        if suite(base)["failed"]:
            raise RuntimeError("invalid baseline")
        rows = [compare(base, case, i, files, tests)
                for i, case in enumerate(cases(snapshot))]
    return {
        "python": sys.version.split()[0], "repeats": len(METHODS),
        "sha256": {f: hashlib.sha256((HERE / f).read_bytes()).hexdigest()
                   for f in ("snapshot.json", "observations.json", "replay.py", "latency.py", "compare.py")},
        "groups": {g: summarize([r for r in rows if r["group"] == g])
                   for g in ("prior_faults", "mutants", "controls")},
        "cases": rows,
    }


if __name__ == "__main__":
    os.environ.pop("RELCHECK_EVENTS", None)
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    print(json.dumps(run(), indent=2, allow_nan=False))
