"""Wall time of the CLI and the fixture's entire suite on the same edits."""
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from .replay import HERE, prepare

CASES = [
    ("documentation", "README.md", "Parcel desk", "Parcel desk helper", []),
    ("surcharge", "parcel/pricing.py", " = 175", " = 1_75", ["e3"]),
    ("weight", "parcel/pricing.py", "+ 999", "+ (999)", ["e3", "e4"]),
]


def measure(case, pairs=10):
    name, filename, before, after, expected = case
    commands = {"relcheck": ["relcheck", "check", "--json"],
                "full": ["unittest", "discover", "-s", "tests"]}
    samples = {label: [] for label in commands}
    with TemporaryDirectory(prefix="parcel-time-") as tmp:
        root = Path(tmp)
        prepare(root)
        target = root / filename
        original = target.read_text(encoding="utf-8")
        if original.count(before) != 1:
            raise ValueError(name)
        for i in range(pairs + 1):
            target.write_text(original if i % 2 else original.replace(before, after), encoding="utf-8")
            for label in (reversed(commands) if i % 2 else commands):
                argv = [sys.executable, "-B", "-m", *commands[label]]
                start = perf_counter()
                proc = subprocess.run(argv, cwd=root, check=True, capture_output=True, timeout=20)
                ms = (perf_counter() - start) * 1000
                if label == "relcheck":
                    rows = json.loads(proc.stdout)
                    if [(r["edge"], r["status"]) for r in rows] != [(e, "pass") for e in expected]:
                        raise ValueError(f"Unexpected selection for {name}")
                elif b"Ran 7 tests in " not in proc.stderr:
                    raise ValueError("Expected the full seven-test suite")
                if i:
                    samples[label].append(round(ms, 3))
    return {"case": name, "selected": expected, "samples_ms": samples,
            "median_ms": {label: round(median(data), 2) for label, data in samples.items()}}


if __name__ == "__main__":
    os.environ.pop("RELCHECK_EVENTS", None)
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    os.environ["PYTHONPATH"] = str(HERE.parents[1])
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    print(json.dumps([measure(c) for c in CASES], indent=2))
