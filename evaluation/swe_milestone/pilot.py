"""Full paired comparison. Only upstream evaluator outputs are ground truth."""
from __future__ import annotations

from collections import Counter
import json
import shutil
import subprocess

from . import adapter, metrics

DATA_REV = "3500478e740d42583277c2658aa7729eb36e10f4"
ARMS = ("baseline", "relcheck")


def validate_revisions(harness, data):
    for root, revision in ((harness, adapter.UPSTREAM_REV), (data, DATA_REV)):
        git = ["git", "-C", str(root)]
        if subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() != revision:
            raise ValueError(f"Wrong revision of {root}. Expected {revision}")
        if subprocess.run([*git, "diff", "--quiet", "HEAD"]).returncode:
            raise ValueError(f"Modified benchmark sources in {root}")


def inspect_task(harness, data, project="navidrome"):
    """Validate the pinned inputs before launching either paid worker."""
    from harness.e2e.dag import DAGManager
    repo = data / adapter.PROJECTS[project]
    validate_revisions(harness, data)
    dag = DAGManager(repo / "dependencies.csv")
    ids = sorted(dag.all_milestones)
    size = {"navidrome": (9, 9), "scikit-learn": (12, 14)}[project]
    if ((len(ids), len(dag.dependencies_info)) != size or (repo / "additional_dependencies.csv").exists()
            or (repo / "non-graded_milestone_ids.txt").exists()):
        raise ValueError(f"Expected the complete v1.0.2 {project} DAG")
    roots = sorted(dag.get_next_runnable())
    checks = {}
    while not dag.is_done():
        choices = sorted(dag.get_next_runnable())
        if not choices:
            raise ValueError("Unreachable milestones")
        for key in choices:
            if not (repo / "srs" / key / "SRS.md").read_text().strip():
                raise ValueError(f"Empty specification for {key}")
            path = repo / "test_results" / key / f"{key}_classification.json"
            summary = json.loads(path.read_text())["summary"]
            checks[key] = {k: summary[k] for k in ("fail_to_pass", "none_to_pass", "pass_to_pass")}
            dag.mark_complete(key)  # Traverse the DAG only. Never write state or run a solver.
    if sorted(checks) != ids:
        raise ValueError("Incomplete DAG traversal")
    return {"repo": repo.name, "version": adapter.VERSION, "data_revision": DATA_REV,
            "harness_revision": adapter.UPSTREAM_REV, "roots": roots,
            "dependencies": len(dag.dependencies_info), "classifications": checks}


def pull_images(harness, tags):
    manifest = harness / "manifests" / f"digests-{adapter.VERSION}.tsv"
    digests = dict(line.split("\t") for line in manifest.read_text().splitlines() if line.strip())
    for tag in tags:
        subprocess.run(["docker", "pull", digests[tag]], check=True)
        subprocess.run(["docker", "tag", digests[tag], tag], check=True)


def _matches_cached_config(data_dir, digest, info):
    # docker load sometimes drops registry tags. Its config digest commits to
    # the uncompressed rootfs layers, architecture and executable configuration.
    import hashlib
    path = data_dir / "runtime/oci/blobs/sha256" / digest.removeprefix("sha256:")
    if not info or not path.is_file():
        return False
    content = path.read_bytes()
    if "sha256:" + hashlib.sha256(content).hexdigest() != digest:
        return False
    return info.get("Id") == json.loads(content)["config"]["digest"]


def required_images(harness, ids, project="navidrome"):
    prefix = f"swe-milestone/{adapter.PROJECTS[project]}__"
    images = {prefix + key.lower() + ":" + adapter.VERSION for key in ("base-offline", *ids)}
    manifest = harness / "manifests" / f"digests-{adapter.VERSION}.tsv"
    digests = dict(line.split("\t") for line in manifest.read_text().splitlines() if line.strip())
    if images - digests.keys():
        raise ValueError("Incomplete official image manifest")
    return {tag: digests[tag].split("@")[1] for tag in sorted(images)}


def docker_preflight(harness, ids, project="navidrome"):
    """Verify the daemon and the exact offline base + one evaluator per milestone."""
    images = required_images(harness, ids, project)
    if not shutil.which("docker"):
        return {"ready": False, "reason": "docker_not_installed", "required": len(images)}
    try:
        subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return {"ready": False, "reason": "docker_unavailable", "required": len(images)}
    missing = []
    for tag in sorted(images):
        result = subprocess.run(["docker", "image", "inspect", tag], capture_output=True,
                                text=True, timeout=30)
        info = json.loads(result.stdout)[0] if result.returncode == 0 else {}
        digest = images[tag]
        if (not any(ref.endswith("@" + digest) for ref in info.get("RepoDigests") or [])
                and (info.get("Descriptor") or {}).get("digest") != digest
                and not _matches_cached_config(data_dir=harness.parent, digest=digest, info=info)):
            missing.append(tag)
    return {"ready": not missing, "required": len(images), "missing_or_changed": missing}


def read_events(path):
    if path.is_file():
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    event = None
                yield event if isinstance(event, dict) else {}


def graph_usage(events):
    """Partition graph results using observed events only. Never infer a fix from a pass."""
    state = {}
    phases, repeats, triggers = Counter(), Counter(), Counter()
    empty = 0
    for row in events:
        op, edge = row["action"], row.get("id")
        if row.get("exit_code") == 0:
            if op in {"create", "link"}:
                state[edge] = "after_create"
            elif op in {"update", "relink"}:
                state[edge] = "after_update"
            elif op in {"delete", "unlink"}:
                state.pop(edge, None)
        if op == "check" and row.get("exit_code") == 0 and row.get("results") == []:
            empty += 1
        for result in row.get("results", []):
            key = result.get("id")
            if not isinstance(key, str) or not key.startswith("graph:"):
                continue
            if result.get("review"):
                phase = ("review_changed" if result.get("section_changed") else
                         "review_staged" if row.get("mode") == "staged" else "review_requested")
                phases[phase] += 1
                continue
            if row.get("mode") == "staged":
                phases["staged"] += 1
                continue
            prior = state.get(key)
            if prior in {"after_create", "after_update"}:
                phase = prior
            elif prior is None:
                phase = "unknown_history"
            elif op != "check":
                phase = "explicit_recheck"
            elif prior == "pass":
                phase = "incremental_after_pass"
                repeats[result["status"]] += 1
                changed = result.get("section_changed")
                triggers["unknown" if changed is None else "section" if changed else "other"] += 1
            else:
                phase = "incremental_after_nonpass"
            phases[phase] += 1
            state[key] = result["status"]
    return {"phases": dict(phases), "incremental_outcomes": dict(repeats),
            "incremental_triggers": dict(triggers), "empty_checks": empty}


def tool_stats(path):
    """Observed invocations are separate from requests inferred from the shell transcript."""
    actions, results, cache = Counter(), Counter(), Counter()
    milliseconds = failures = check_ms = 0
    successful = Counter()
    check_ops = {"verify", "check", "hook"}
    events = list(read_events(path))
    for row in events:
        if not isinstance(row.get("action"), str) or type(row.get("elapsed_ms")) not in (int, float):
            return {"invalid": True}
        actions[row["action"]] += 1
        if row.get("exit_code") == 0:
            successful[row["action"]] += 1
        if row["action"] in check_ops:
            check_ms += row["elapsed_ms"]
        failures += row.get("exit_code") != 0
        milliseconds += row["elapsed_ms"]
        for result in row.get("results", []):
            results[result["status"]] += 1
            if result.get("judge_cache"):
                cache[result["judge_cache"]] += 1
    if not actions and not path.is_file():
        return None
    return {"actions": dict(actions), "nonzero_exits": failures, "elapsed_ms": round(milliseconds, 2),
            "successful_mutations": {
                "create": successful["create"] + successful["link"],
                "update": successful["update"] + successful["relink"],
                "delete": successful["delete"] + successful["unlink"]},
            "check_invocations": sum(actions[op] for op in check_ops),
            "check_elapsed_ms": round(check_ms, 2),
            "checks": dict(results), "judge_cache": dict(cache), "graph_usage": graph_usage(events)}


def trial_usage(trial, rates=None):
    """Reconcile stdout with the official parser and the native cumulative counter."""
    retry = trial / "resume_retry_state.json"
    state = json.loads(retry.read_text()) if retry.is_file() else {}
    rotated = (state.get("last_policy_decision") or {}).get("policy") == "start_new_session"
    usage = metrics.summarize(read_events(trial / "log/agent_stdout.txt"), rates=rates,
                              allow_rotation=rotated)
    stats_file = trial / "agent_stats.json"
    stats = json.loads(stats_file.read_text()) if stats_file.is_file() else {}
    summary = stats.get("summary", {})
    usage["model_calls"] = summary.get("total_turns")
    usage["agent_duration_ms"] = summary.get("duration_ms")
    usage["agent_wall_clock_ms"] = summary.get("wall_clock_ms")
    usage["session_count"] = summary.get("session_count")
    usage["native_usage_units"] = len(stats["usage_units"]) if "usage_units" in stats else None
    # Verify one final snapshot per rollout, without exposing thread IDs.
    files = list((trial / "log/codex").glob("*.jsonl"))
    usage["rollout_files"] = len(files)
    totals = []
    for path in files:
        last = None
        for event in read_events(path):
            if event.get("type") != "event_msg":
                continue
            payload = event.get("payload") or {}
            if payload.get("type") == "token_count":
                total = (payload.get("info") or {}).get("total_token_usage")
                if total:
                    last = total
        if last:
            totals.append(last)
    if totals or usage["distinct_threads"] > 1:
        keys = ("input_tokens", "cached_input_tokens", "output_tokens")
        def snapshots(rows):
            return Counter(tuple(row.get(k) for k in keys) for row in rows)
        same = (len(files) == len(totals) and usage["total_tokens"] is not None
                and snapshots(totals) == snapshots(usage["thread_totals"]))
        usage["rollout_matches_stdout"] = same
        if same and all(type(t.get("reasoning_output_tokens")) is int and
                        0 <= t["reasoning_output_tokens"] <= t["output_tokens"] for t in totals):
            usage["reasoning_output_tokens"] = sum(t["reasoning_output_tokens"] for t in totals)
        if not same:
            usage["errors"].append("rollout_mismatch")
            usage["complete"] = usage["usage_complete"] = False
            usage["estimated_usd"] = None
    return usage


def failed_setup(trial, arm):
    """Only definitive pre-queue failures can be abandoned without replaying work."""
    stats = trial / "agent_stats.json"
    profile = trial / "relcheck-profile.json"
    log = trial / "orchestrator.log"
    if not all(p.is_file() for p in (stats, profile, log, trial / "trial_metadata.json")):
        return False
    if (trial / "evaluation").exists() or (trial / "TASK_QUEUE.md").exists():
        return False
    if any(p.is_file() for p in (trial / "log").rglob("*")):
        return False
    summary = json.loads(stats.read_text()).get("summary", {})
    if any(summary.get(key) != 0 for key in ("total_turns", "total_tool_calls", "session_count")):
        return False
    text = log.read_text()
    return (json.loads(profile.read_text()).get("arm") == arm
            and "Setting up E2E environment" in text and "Cleanup complete." in text
            and "task queue populated" not in text and "Starting E2E Agent" not in text)


def trial_name(repo, name, arm, *, retry=False):
    """Keep the same trial after any real work. Never alter prior trial directories."""
    parent = repo / "e2e_trial"
    for i in range(1, 1000):
        candidate = f"{name}_{arm}_{i:03d}"
        if not failed_setup(parent / candidate, arm):
            return candidate
        if not retry and not (parent / f"{name}_{arm}_{i + 1:03d}").exists():
            return candidate
    raise ValueError("No free trial number")


def collect(repo, trial_name, ids, rates=None):
    """Do not assign a model score to an incomplete or infrastructure-invalid run."""
    from harness.e2e import collect_results as official
    trial = repo / "e2e_trial" / trial_name
    if not (trial / "relcheck-profile.json").is_file():
        return {"status": "not_run", "score": None}
    metadata = trial / "trial_metadata.json"
    actual = json.loads(metadata.read_text()) if metadata.is_file() else {}
    runtime = {key: actual.get(key) for key in ("agent_version", "agent_image_id", "model",
               "benchmark_version", "reasoning_effort", "timeout_seconds", "prompt_version")}
    rows, sources = official.load_e2e_results(repo, trial_name)
    details = {}
    invalid = False
    for mid in ids:
        row = rows.get(mid)
        if not row or row.get("eval_status") in ("not_run", "pending", "running"):
            continue
        # The official loader may relabel a summary-only Docker error as a
        # failed compilation. Never pair that failure with an actual score.
        infra = bool(official.is_infra_invalid(row) or row.get("infrastructure_failure")
                     or row.get("eval_status") == "error"
                     or (row.get("error") and not row.get("_from_eval_result")
                         and not row.get("test_summary")))
        invalid |= infra
        details[mid] = {
            "status": "infra_invalid" if infra else row.get("eval_status"),
            "resolved": None if infra else official.is_resolved(row),
            "score": None if infra else official.calculate_score_reliable(row),
            "tests": row.get("test_summary"), "infra_invalid": infra,
        }
    summary = official.compute_repo_summary(repo, [trial_name]) if details else {}
    full = len(details) == len(ids) == summary.get("evaluated") and not summary.get("error")
    profile = json.loads((trial / "relcheck-profile.json").read_text())
    if summary and profile.get("model") == "gpt-6-luna":
        # This revision uses an unrelated fallback price for unknown models.
        summary["cost"] = None
        summary["cost_unavailable"] = "no_matching_model_rate"
    invalid |= not details and failed_setup(trial, profile["arm"])
    status = "infra_invalid" if invalid else "complete" if full else "incomplete"
    setup_error = trial / "relcheck-setup-error.json"
    return {
        "status": status, "score": summary.get("score_reliable") if status == "complete" else None,
        "profile": profile, "runtime": runtime,
        "setup_error": json.loads(setup_error.read_text()) if setup_error.is_file() else None,
        "sources": sources, "milestones": details, "missing": sorted(set(ids) - details.keys()),
        "official": summary, "usage": trial_usage(trial, rates),
        "observed_relcheck": tool_stats(trial / "relcheck-events.jsonl"),
    }


def compare(arms):
    a, b = (arms[k] for k in ARMS)
    if any(r["status"] != "complete" or r["score"] is None for r in (a, b)):
        return None
    if a.get("runtime") != b.get("runtime"):
        return None
    left, right = (dict(r["profile"]) for r in (a, b))
    if left.pop("arm") != "baseline" or right.pop("arm") != "relcheck":
        return None
    if left.pop("tool_sha256") or not right.pop("tool_sha256") or left != right:
        return None
    delta = {"score_points": b["score"] - a["score"],
             "resolved": b["official"]["resolved"] - a["official"]["resolved"]}
    if all(row["usage"]["usage_complete"] for row in (a, b)):
        for key in ("total_tokens", "input_tokens", "cached_input_tokens", "uncached_input_tokens",
                    "output_tokens", "reasoning_output_tokens", "model_calls", "turns", "tool_calls",
                    "tool_failures", "agent_duration_ms", "agent_wall_clock_ms", "estimated_usd"):
            x, y = a["usage"].get(key), b["usage"].get(key)
            if x is not None and y is not None:
                delta[key] = y - x
    if all("worker_elapsed_seconds" in row for row in (a, b)):
        delta["worker_elapsed_seconds"] = round(b["worker_elapsed_seconds"] - a["worker_elapsed_seconds"], 3)
    return delta
