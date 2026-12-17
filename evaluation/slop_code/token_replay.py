"""Offline token comparison on the preserved 5-stage database trial. No solver execution."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

from . import from_001, pilot
from .from_001 import SKILL

TRIAL = pilot.BASE / "runs/database_migration_required_001"


def frozen(directory):
    """Only run the known pre-trial RelCheck distribution, never participant code."""
    files, hint, required = from_001.distribution(TRIAL / "initial-treatment.tar")
    for name, text in files.items():
        if name.startswith("relcheck/"):
            dest = directory / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
    return hint + required, files[SKILL]


def snapshot(step):
    with tarfile.open(TRIAL / "relcheck" / str(step) / "snapshot.tar") as archive:
        graph = json.load(archive.extractfile("./.relcheck/graph.json"))
        if (not graph["edges"] or any(e["check"]["type"] != "review" for e in graph["edges"])
                or any(s["file"] != "migration_tool.py" or s.get("anchor_blob") for s in graph["sections"])):
            raise ValueError("expected settled single-file reviews")
        return archive.extractfile("./migration_tool.py").read(), graph


def run(tool, step, end, compact, count, *, plain_list=False):
    """Show the same saved questions before and after an optional source replacement."""
    code, graph = snapshot(step)
    ids = ["graph:" + e["id"] for e in graph["edges"]]
    with TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        source = cwd / "migration_tool.py"
        log = cwd / ".relcheck/events.jsonl"
        env = {"PATH": os.environ["PATH"], "HOME": tmp, "RELCHECK_EVENTS": str(log)}
        subprocess.run(["git", "init", "-q"], cwd=tmp, env=env, check=True, capture_output=True)

        def cli(*args):
            command = [sys.executable, "-I", "-B", "-c",
                       "import sys; sys.path.insert(0, sys.argv[1]); from relcheck.cli import main; "
                       "sys.exit(main(sys.argv[2:]))", str(tool), *args]
            return subprocess.check_output(command, cwd=tmp, env=env, text=True, timeout=20)

        source.write_bytes(code)
        cli("init", "--no-hook", "--no-discover", "--no-llm")
        (cwd / ".relcheck/graph.json").write_text(json.dumps(graph))
        listing = cli("list") if compact or plain_list else cli("list", "--json")
        if end != step:
            source.write_bytes(snapshot(end)[0])
        flags = [] if not compact else (["--review"] if len(ids) == 1 else
                                        [arg for key in ids for arg in ("--review", key)])
        output = [cli("check", *flags)]
        check = json.loads(log.read_bytes().splitlines()[-1])
        fired = {r["id"] for r in check["results"] if r.get("section_changed")}
        missing = set(ids) - {r["id"] for r in check["results"]}
        if missing and not compact:
            # Let the old CLI batch a cold read as well. Never repeat a triggered result.
            if len(missing) == len(ids) and len(ids) > 1:
                output.append(cli("verify", "--brief"))
            else:
                output.extend(cli("verify", "--edge", key, "--brief") for key in sorted(missing))
        events = [json.loads(line) for line in log.read_bytes().splitlines()]
        reviews = [r["id"] for event in events for r in event.get("results", [])
                   if r.get("review") and r["status"] == "warn"]
        if sorted(reviews) != sorted(ids):
            raise ValueError("missing or repeated review")
        for edge in graph["edges"]:
            question = edge["check"]["spec"]
            if question not in listing or sum(text.count(question) for text in output) != 1:
                raise ValueError("question omitted or repeated in post-edit output")
        measured = dict(commands=1 + len(output), listing=count(listing),
                        checking=sum(count(text) for text in output))
        return measured, fired, len(ids)


def compare(count, *, use_001=False):
    with TemporaryDirectory() as tmp:
        old = Path(tmp)
        old_prompt, old_skill = frozen(old)
        treatment = pilot.guided_001() if use_001 else pilot.LOCAL
        updated = pilot.treatment_hint(required=True, treatment=treatment)
        skill = json.loads(treatment.payload)[SKILL]
        sizes = dict(frozen=dict(prompt=count(old_prompt), skill=count(old_skill)),
                     updated=dict(prompt=count(updated), skill=count(skill)))
        rows = []
        for step, end in [(n, n) for n in range(1, 6)] + [(n, n+1) for n in range(1, 5)]:
            prior, before, total = run(old, step, end, False, count)
            if use_001:
                after, now, _ = run(old, step, end, False, count, plain_list=True)
            else:
                after, now, _ = run(pilot.PROJECT, step, end, True, count)
            if before != now:
                raise ValueError("different change attribution")
            rows.append(dict(start=step, end=end, reviews=total, changed=len(now),
                             frozen=prior, updated=after))
        return dict(guidance=sizes, samples=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-001", action="store_true", help="Compare the original and revised 001 guidance")
    args = parser.parse_args()
    import tiktoken
    # tiktoken otherwise tries a download on a cold cache.
    cache = Path(os.getenv("TIKTOKEN_CACHE_DIR") or ".") / "fb374d419588a4632f3f557e76b4b70aebbca790"
    if (not os.getenv("TIKTOKEN_CACHE_DIR") or not cache.is_file()
            or hashlib.sha256(cache.read_bytes()).hexdigest() !=
            "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"):
        raise SystemExit("Point TIKTOKEN_CACHE_DIR at the cached o200k_base encoding.")
    encoding = tiktoken.get_encoding("o200k_base")

    def measure(text):
        return len(encoding.encode_ordinary(text))

    print(json.dumps(dict(encoding=encoding.name, **compare(measure, use_001=args.from_001)), indent=2))
