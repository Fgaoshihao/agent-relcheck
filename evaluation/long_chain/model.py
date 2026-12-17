"""Meter the WTForms pilot. The caller supplies an isolated experiment directory."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path
from uuid import UUID

BASE = Path(os.environ.get("RELCHECK_BENCH_DIR", ".")).resolve()
CONF = BASE / "config.json"
FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def usage_delta(total, last):
    delta = {key: total[key] - last.get(key, 0) for key in FIELDS}
    if (min(delta.values()) < 0 or delta["cached_input_tokens"] > delta["input_tokens"]
            or delta["reasoning_output_tokens"] > delta["output_tokens"]):
        raise ValueError("Inconsistent CLI usage counters")
    return delta


def response_usage(session, thread, turn_number, cli_delta):
    """Count each solver response once, including CLI-omitted compactions."""
    turns, ids, samples = {}, set(), []
    with session.open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            if event["type"] != "token_usage_record":
                continue
            data = event["payload"]
            if data["thread_id"] != thread or data["response_id"] in ids:
                raise ValueError("Mismatched session or repeated response")
            ids.add(data["response_id"])
            if turns.setdefault(data["turn_id"], len(turns) + 1) == turn_number:
                samples.append(usage_delta(data["usage"], {}))
    if not samples or len(turns) != turn_number:
        raise ValueError("Incomplete per-response usage")
    measured = {k: sum(row[k] for row in samples) for k in FIELDS}
    if any(measured[k] < cli_delta[k] for k in FIELDS):
        raise ValueError("Response records do not cover CLI counters")
    return measured, samples


def _meter(events, prior, judge):
    if not events or events[-1]["type"] != "turn.completed":
        raise RuntimeError("Incomplete model turn. Inspect its event file before resuming.")
    thread = str(UUID(next(e["thread_id"] for e in events if e["type"] == "thread.started")))
    if prior and prior[-1]["thread"] != thread:
        raise RuntimeError("Solver session changed unexpectedly")
    totals = events[-1]["usage"]
    cli_delta = usage_delta(totals, prior[-1]["totals"] if prior else {})
    if judge:
        measured, samples = cli_delta, []
    else:
        home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        paths = list((home / "sessions").glob(f"**/*-{thread}.jsonl"))
        if len(paths) != 1:
            raise RuntimeError("Missing unique solver usage log. Refusing to omit compaction costs.")
        measured, samples = response_usage(paths[0], thread, len(prior) + 1, cli_delta)
    return dict(thread=thread, totals=totals, cli_delta=cli_delta, delta=measured, responses=samples)


def _cost(record):
    delta = record["delta"]
    return delta["input_tokens"] - delta["cached_input_tokens"] + delta["output_tokens"]


def _csv(path, turns):
    columns = ["seq", "arm", "step", "kind", "model", "seconds"]
    with path.open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow([*columns, *FIELDS, "uncached_plus_output"])
        for row in turns:
            writer.writerow([*(row[k] for k in columns), *(row["delta"][k] for k in FIELDS), _cost(row)])


def costs_by_role(turns):
    """Count repairs against the solver budget, but expose their cost separately."""
    def totals(rows):
        usage = {k: sum(r["delta"][k] for r in rows) for k in FIELDS}
        return dict(calls=len(rows), **usage, total_tokens=usage["input_tokens"] + usage["output_tokens"],
                    uncached_plus_output=sum(map(_cost, rows)), seconds=round(sum(r["seconds"] for r in rows), 3))

    return dict(main=totals([r for r in turns if r["kind"] in ("solve", "followup")]),
                repair=totals([r for r in turns if r["kind"] == "repair"]),
                judge=totals([r for r in turns if r["judge"]]), total=totals(turns))


def call(arm, step, kind, prompt, judge=False):
    cfg = read(CONF)
    folder = BASE / "run" / arm
    logs = folder / "turns"
    logs.mkdir(exist_ok=True, parents=True)
    turns = [read(path) for path in sorted(logs.glob("*.json"))]
    solver = [r for r in turns if not r["judge"]]
    # A correction sees only the failed sections. Its fresh thread gets full
    # per-response metering but must never be resumed by the next issue.
    prior = [] if judge or kind == "repair" else [r for r in solver if r["kind"] != "repair"]
    if (sum(map(_cost, solver)) >= cfg["solver_uncached_stop"]
            or sum(map(_cost, turns)) >= cfg["arm_uncached_stop"]
            or (judge and len(turns) - len(solver) >= cfg["max_judges"])):
        raise RuntimeError("budget stop")
    model = cfg["judge" if judge else "solver"]
    cmd = ["codex", "exec", "--skip-git-repo-check", "-s", "read-only", "--json",
           "-m", model, "-c", 'model_reasoning_effort="low"',
           "-c", f"model_auto_compact_token_limit={cfg['compact_at']}"]
    if judge:
        cmd.append("--ephemeral")
    if prior:
        cmd.extend(["resume", prior[-1]["thread"]])
    cwd = folder / "empty"
    cwd.mkdir(exist_ok=True)
    seq = len(turns) + 1
    key = logs / f"{seq:03}"
    start = time.monotonic()
    # Exclusive create prevents billing a failed or unaccounted attempt twice.
    with key.with_suffix(".events").open("x", encoding="utf-8") as stream:
        subprocess.run([*cmd, "-"], input=prompt, encoding="utf-8", cwd=cwd,
                       stdout=stream, stderr=subprocess.PIPE, timeout=300, check=True)
    seconds = round(time.monotonic() - start, 3)
    events = [json.loads(line) for line in key.with_suffix(".events").read_text(encoding="utf-8").splitlines()]
    usage = _meter(events, prior, judge)
    items = [e["item"] for e in events if e["type"] == "item.completed"]
    answer = "\n".join(x["text"] for x in items if x["type"] == "agent_message"
                       and x.get("phase") in ("final_answer", None))
    record = dict(seq=seq, arm=arm, step=step, kind=kind, judge=judge, model=model,
                  seconds=seconds, prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
                  answer=answer, **usage)
    write(key.with_suffix(".json"), record)
    _csv(folder / "costs.csv", [*turns, record])
    write(folder / "costs-by-role.json", costs_by_role([*turns, record]))
    return answer
