"""Replay recorded judge traffic and malformed edits without invoking a model."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

from relcheck.engine import Engine
from relcheck.llm.cache import JudgeCache
from relcheck.llm.client import JUDGE_SYSTEM, parse_verdict

from .actions import apply_edits, parse_action
from .model import costs_by_role
from .series import REVIEW_INSTRUCTION, Reviewer, check_graph

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE.parent / "wtforms-8-2026-12-13/evidence.zip"


class Playback(Reviewer):
    """Any unrecorded model request is a hard error, with no network fallback."""
    def __init__(self, archive, records):
        self.model = records[0]["model"]
        self.calls = []
        self.replies = {}
        for row in records:
            key = f"judge/{row['seq']:03}"
            data = archive.read(key + ".input")
            if hashlib.sha256(data).hexdigest() != row["prompt_sha256"]:
                raise ValueError("Archived judge input differs from usage log")
            self.replies.setdefault(data.decode(), archive.read(key + ".output").decode())

    def complete(self, prompt, system=""):
        message = system + REVIEW_INSTRUCTION + prompt
        self.calls.append(message)
        return self.replies[message]


def judge_replay(archive, records, root):
    model = Playback(archive, records)
    hits, skipped = [], []
    for row in records:
        key = f"judge/{row['seq']:03}"
        data = archive.read(key + ".input").decode()
        head = JUDGE_SYSTEM + REVIEW_INSTRUCTION + "Question: "
        if not data.startswith(head) or not data.endswith("\n"):
            raise ValueError("Unexpected archived prompt format")
        question, evidence = data[len(head):-1].split("\n\nEvidence:\n", 1)
        v, source = JudgeCache(root).judge(model, question, evidence)
        orig = parse_verdict(archive.read(key + ".output").decode())
        def status(verdict):
            return "pass" if verdict.ok else "fail" if verdict.confidence >= 0.8 else "warn"
        if status(v) != status(orig):
            raise ValueError(f"Changed decision at {key}")
        if source == "hit":
            hits.append(row["seq"])
            skipped.append(row["delta"])
    totals = {k: sum(x[k] for x in skipped) for k in ("input_tokens", "cached_input_tokens", "output_tokens")}
    return dict(requests=len(records), provider_calls=len(model.calls), cache_hits=hits,
                unchanged_statuses=len(records), skipped_tokens=totals,
                skipped_total=totals["input_tokens"] + totals["output_tokens"])


def _patch(root, data, reverse=False):
    if data:
        cmd = ["git", "apply", "--whitespace=nowarn"]
        if reverse:
            cmd.append("-R")
        subprocess.run(cmd + ["-"], input=data, cwd=root, check=True)


def graph_replay(archive, records, root, proposals):
    """Reconstruct all graph checks and validate each proposal against its own issue baseline."""
    model = Playback(archive, records)
    engine = Engine(root)
    engine.init(discover=False, use_llm=False)
    applied, rejected, hits, total = [], [], 0, 0
    for i in range(1, 9):
        prefix = f"run/relcheck/{i}"
        row = json.loads(archive.read(prefix + ".score.json"))
        for seq, edits in proposals.get(i, []):
            with tempfile.TemporaryDirectory() as temp:
                copy = Path(temp)
                shutil.copytree(root / "src", copy / "src")
                try:
                    apply_edits(copy, edits)
                    applied.append(seq)
                except (SyntaxError, ValueError):
                    rejected.append(seq)
        first = archive.read(prefix + ".initial.patch")
        final = archive.read(prefix + ".patch")
        _patch(root, first)
        batch = check_graph(root, model, row["relation"])
        if prefix + ".candidate.json" in archive.namelist():
            _patch(root, first, reverse=True)
            _patch(root, final)
            batch += check_graph(root, model, repair=True)
        elif first != final:
            raise ValueError(f"Missing initial candidate for step {i}")
        def signature(items):
            return [(r["edge_id"], r["phase"], r["status"]) for r in items]
        if signature(batch) != signature(row["judgments"]):
            raise ValueError(f"Graph replay differs at issue {i}: {signature(batch)}")
        hits += sum(r["evidence"].get("judge_cache") == "hit" for r in batch)
        total += len(batch)
    return dict(judgments=total, provider_calls=len(model.calls), cache_hits=hits,
                edits_applied_independently=applied, edits_not_applicable=rejected)


def replay_gates(archive, usage):
    """Inspect the old trajectory. Do not infer prices or scores for a new run."""
    empty, unchanged, affected = [], [], set()
    for step in range(1, 9):
        prefix = f"run/relcheck/{step}"
        first = archive.read(prefix + ".initial.patch")
        if not first:
            empty.append(step)
            affected.update(t["seq"] for t in usage["turns"]
                            if t["step"] == step and t["kind"] in ("repair", "judge"))
        if prefix + ".candidate.json" in archive.namelist() and first == archive.read(prefix + ".patch"):
            unchanged.append(step)
    rows = [t for t in usage["turns"] if t["seq"] in affected]
    return dict(no_initial_change=empty, unchanged_after_repair=unchanged,
                historical_calls_on_empty_steps=costs_by_role(rows))


def audit(upstream=None):
    with ZipFile(ARCHIVE) as archive, tempfile.TemporaryDirectory() as temp:
        usage = json.loads(archive.read("run/relcheck/usage.json"))
        records = [t for t in usage["turns"] if t["judge"]]
        bad = json.loads((HERE / "rejected-actions.json").read_text(encoding="utf-8"))
        if [r["seq"] for r in bad] != usage["invalid_json_subset"]["sequences"]:
            raise ValueError("Malformed action fixture is incomplete")
        recovered, rejected, proposals = [], [], {}
        for rec in bad:
            try:
                action, repaired = parse_action(rec["answer"])
            except ValueError:
                rejected.append(rec["seq"])
            else:
                if not repaired:
                    raise ValueError("Expected a malformed action")
                recovered.append(rec["seq"])
                proposals.setdefault(rec["step"], []).append((rec["seq"], action["edits"]))
        root = Path(temp) / "requests"
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        report = dict(judge=judge_replay(archive, records, root), actions=dict(
            recorded=len(bad), parsed_after_suffix_removal=recovered, rejected=rejected))
        report["gates"] = replay_gates(archive, usage)
        if upstream:
            project = Path(temp) / "project"
            shutil.copytree(upstream, project, ignore=shutil.ignore_patterns(".git", ".relcheck", "__pycache__"))
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            report["graph"] = graph_replay(archive, records, project, proposals)
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, help="Clean WTForms starting tree for full graph replay")
    print(json.dumps(audit(parser.parse_args().upstream), indent=2))
