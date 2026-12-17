"""Replay the finished fixture with the installed RelCheck. No model or benchmark runner."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from relcheck.engine import Engine

HERE = Path(__file__).resolve().parent
FAULTS = [
    ("service", "parcel/save.py", ", item.service]", ", 'standard']"),
    ("validation", "parcel/model.py", 'raise ValueError(f"Unknown service: {self.service!r}")', "pass"),
    ("surcharge", "parcel/pricing.py", "charge += EXPRESS_SURCHARGE_CENTS", "charge += 2 * EXPRESS_SURCHARGE_CENTS"),
    ("precision", "parcel/load.py", "if remainder:", "if False and remainder:"),
    ("columns", "parcel/load.py", "if len(weights) != 1:", "if len(weights) == 0:"),
    ("conversion", "parcel/load.py", "scale = 1000 if unit", "scale = 100 if unit"),
]
CONTROLS = [
    ("test-only", "tests/test_basic.py", "def test_roundtrip(self):",
     "def test_roundtrip(self):\n        self.fail('changed test')"),
    ("doc-only", "README.md", "Parcel desk", "Parcel desk helper"),
]


def prepare(root, extra_test=False):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
    for filename, text in json.loads((HERE / "snapshot.json").read_text(encoding="utf-8")).items():
        target = root / filename
        if not target.resolve().is_relative_to(root.resolve()):
            raise ValueError(filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    engine = Engine(root)
    engine.init(discover=False, use_llm=False)
    recorded = json.loads((HERE / "observations.json").read_text(encoding="utf-8"))
    for edge in recorded["final_relations"]:
        spec = edge["check"]
        if extra_test and edge["id"] == "graph:e4":
            spec += " tests.test_basic.BasicTest.test_invalid_weights"
        engine.link(edge["source"], edge["target"], "contract", edge["type"], spec, pending=True)
    if engine.check().exit_code:
        raise RuntimeError("clean snapshot failed")
    return engine


def replay(case, extra_test):
    name, path, before, after = case
    with TemporaryDirectory(prefix="parcel-replay-") as tmp:
        root = Path(tmp)
        engine = prepare(root, extra_test)
        target = root / path
        original = target.read_text(encoding="utf-8")
        if original.count(before) != 1:
            raise ValueError(name)
        target.write_text(original.replace(before, after), encoding="utf-8")
        run = engine.check()
        full = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"],
                              cwd=root, capture_output=True, timeout=20)
        target.write_text(original, encoding="utf-8")
        if run.exit_code > 1 or full.returncode not in (0, 1) or engine.check().exit_code:
            raise RuntimeError(f"unexpected check or recovery error for {name}")
        return {"case": name, "full_suite_exit": full.returncode, "relcheck_exit": run.exit_code,
                "results": {r.edge_id: r.status.value for r in run.results}}


if __name__ == "__main__":
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    print(json.dumps({
        "recorded_selection": [replay(c, False) for c in FAULTS],
        "posthoc_with_invalid_weight_test": [replay(c, True) for c in FAULTS],
        "controls": [replay(c, False) for c in CONTROLS],
    }, indent=2))
