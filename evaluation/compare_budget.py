"""Replay budget decisions against prepared checks; no model or token meter is involved."""

import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from relcheck import create
from relcheck.calibration import calibrate
from relcheck.config import parse_config
from relcheck.planner import propose
from relcheck.probe import verify


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/pages"


def replay():
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "pages"
        shutil.copytree(EXAMPLE, root)
        config = root / "relations.toml"
        config.unlink()  # The experiment starts with no registered relationship.
        script = root / "checks/page_number.py"
        strong = script.read_text(encoding="utf-8")
        basic = strong.replace('("A", "B", "C")', '("A",)')
        hints = [("page-number", "high"), ("toolbar-wording", "low")]
        for tokens, seconds in [(100, 10), (350, 25), (950, 65)]:
            plan = propose([], root, tokens=tokens, seconds=seconds, candidates=hints)
            pick = next(d for d in plan["decisions"] if d["id"] == "page-number")
            action = pick["action"]
            if action == "defer":
                yield tokens, seconds, action, None
                continue

            # These two fixture scripts stand in for the agent's authoring work.
            script.write_text(basic if action == "basic" else strong, encoding="utf-8")
            create("README.md::md=#page-number", "pages.py::py=read_page",
                   "checks/page_number.py", id="page-number", config=config)
            edges = parse_config(config.read_text(encoding="utf-8"))
            if verify(edges[0], root)["status"] != "pass":
                raise ValueError("演示的健康基线未通过")

            # An external evaluator always runs the same faults, even for a cheap plan.
            evidence = calibrate(edges[0], root, root / "faults.toml")
            yield tokens, seconds, action, evidence["calibration"]["caught"]
            if action == "basic":
                report = Path(tmp) / "calibration.json"
                report.write_text(json.dumps({"results": [evidence]}), encoding="utf-8")
                next_plan = propose(edges, root, tokens=600, seconds=40, report=report)
                decision = next_plan["decisions"][0]["action"]
                if decision == "strengthen":
                    script.write_text(strong, encoding="utf-8")
                    fixed = calibrate(edges[0], root, root / "faults.toml")
                    yield 600, 40, decision, fixed["calibration"]["caught"]
            config.unlink()


if __name__ == "__main__":
    print("模拟预算（非实际用量）\t规划动作\t独立回放检出数")
    for tokens, seconds, action, caught in replay():
        score = "未建边" if caught is None else f"{caught}/3"
        print(f"{tokens} token / {seconds} s\t{action}\t{score}")
