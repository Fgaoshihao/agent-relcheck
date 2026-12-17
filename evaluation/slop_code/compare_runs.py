"""Compare a treatment-only rerun with both arms of its earlier pair, offline."""
import argparse
import json
from pathlib import Path
import re

from evaluation.swe_milestone.pilot import read_events
from . import report

# The launcher, guidance, treatment and run order can change between these runs.
# Separately audit the frozen launchers and task digests before interpreting a result.
SHARED = ("problem", "checkpoints", "problems", "runner", "model", "effort", "agent", "language",
          "image_ids", "cpu_limit", "timeout_per_checkpoint", "fresh_context", "scoring", "required_review")


def _commands(directory):
    """Count visible command patterns only. Actual reviews come from CLI telemetry."""
    counts = {"list_outline": 0, "check_review": 0}
    for event in read_events(directory / "agent.jsonl"):
        item = event.get("item", {})
        if event.get("type") == "item.completed" and item.get("type") == "command_execution":
            for action, flag in (("list", "outline"), ("check", "review")):
                counts[f"{action}_{flag}"] += len(re.findall(
                    rf"""\brelcheck["']?\s+{action}\s+--{flag}\b""", item.get("command", "")))
    return counts


def compare(previous, rerun):
    old, new = [json.loads((root / "manifest.json").read_bytes()) for root in (previous, rerun)]
    if any(old.get(k) is None or old[k] != new.get(k) for k in SHARED):
        raise ValueError("mismatched trial conditions")
    if old["order"] != ["relcheck", "baseline"] or new["order"] != ["relcheck"]:
        raise ValueError("expected a historical pair and a treatment-only rerun")
    first, second = report.summarize(previous), report.summarize(rerun)
    treatment = second["arms"]["relcheck"]
    if (not first["paired_cases"] or not treatment["totals"]
            or second["arms"]["baseline"]["graded"] or new["checkpoints"] != treatment["graded"]):
        raise ValueError("incomplete or mixed trials")
    steps = range(1, treatment["graded"] + 1)
    comparisons = {}
    for arm, label in (("baseline", "baseline"), ("relcheck", "previous_relcheck")):
        control = first["arms"][arm]
        pairs = report.paired_cases(rerun / "relcheck", previous / arm, steps)
        if not pairs:
            raise ValueError("mismatched case identities")
        comparisons[label] = dict(
            totals=control["totals"],
            rerun_minus_control=report.difference(treatment["totals"], control["totals"]),
            paired_cases=pairs)
    commands = [_commands(rerun / "relcheck" / str(n)) for n in steps]
    return dict(problem=new["problem"], adoption=second["adoption"], rerun=treatment,
                command_mentions=commands, historical_controls=comparisons)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("rerun", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.previous, args.rerun), indent=2, allow_nan=False))
