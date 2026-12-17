"""Summarize SlopCodeBench checkpoints offline. Never copy raw text into a report."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

from evaluation.swe_milestone import metrics, pilot

ARMS = {"relcheck": "工具组", "baseline": "普通组"}
CHECKPOINTS = {"file_backup": 4, "database_migration": 5}
COUNTERS = ("input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens",
            "reasoning_output_tokens", "total_tokens", "model_calls", "turns", "tool_calls",
            "tool_failures", "estimated_usd")
BANDS = ("current", "regression", "total", "current_core")
ACTIONS = {"create", "update", "delete", "list", "init", "link", "unlink", "relink", "check",
           "verify", "setup", "report", "hook"}
OUTCOMES = {"pass", "fail", "warn", "review", "needs_human", "error"}
CACHE = {"hit", "miss", "disabled", "refresh"}


def _object(path):
    if path.is_file():
        try:
            data = json.loads(path.read_bytes())
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    return {}


def _workload(root):
    manifest = Path(root) / "manifest.json"
    problem = _object(manifest).get("problem") if manifest.exists() else "file_backup"
    if not isinstance(problem, str) or problem not in CHECKPOINTS:
        raise ValueError("Unsupported or invalid SlopCodeBench manifest")
    return problem, range(1, CHECKPOINTS[problem] + 1)


def _seconds(value):
    if type(value) in (float, int) and 0 <= value < math.inf:
        return value
    return None


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _plus(values):
    values = list(values)
    return round(sum(values), 3) if values and None not in values else None


def _usage(path, run):
    # Codex counters accumulate inside one checkpoint, not across fresh workspaces.
    stats = metrics.summarize(pilot.read_events(path), allow_rotation=True)
    stats["model_calls"] = _count(run.get("model_calls"))
    reasoning = _count(run.get("reasoning_output_tokens"))
    if reasoning is not None and stats["output_tokens"] is not None and reasoning <= stats["output_tokens"]:
        stats["reasoning_output_tokens"] = reasoning
    return {key: stats[key] for key in (*COUNTERS, "complete", "usage_complete", "errors",
                                         "distinct_threads", "relcheck", "incomplete_tools")}


def _observed(path):
    """Reject malformed events, including free text masquerading as counter keys."""
    if not path.is_file():
        return None
    try:
        stats = pilot.tool_stats(path)
        if (not stats or stats.get("invalid") or set(stats["actions"]) - ACTIONS
                or set(stats["checks"]) - OUTCOMES or set(stats["judge_cache"]) - CACHE
                or _seconds(stats["elapsed_ms"]) is None or _seconds(stats["check_elapsed_ms"]) is None):
            return {"invalid": True}
        return stats
    except (ValueError, KeyError, AttributeError, TypeError, OverflowError):
        return {"invalid": True}


def _adoption(observations):
    if any(row and not row.get("invalid") and
           (sum(row["successful_mutations"].values()) or row["checks"]) for row in observations):
        return "used"
    if any(not row or row.get("invalid") for row in observations):
        return "unknown"
    return "setup_only" if any(row["actions"] for row in observations) else "unused"


def adoption(root):
    """Classify actual CLI events separately from shell commands and prose."""
    _, steps = _workload(root)
    return _adoption([_observed(Path(root) / "relcheck" / str(i) / "events.jsonl") for i in steps])


def _tool_totals(directory, rows):
    stats = [r["observed_relcheck"] for r in rows]
    if any(not stat or stat.get("invalid") for stat in stats):
        return None
    totals = {}
    for key in ("actions", "checks", "judge_cache", "successful_mutations"):
        counter = Counter()
        for stat in stats:
            counter.update(stat[key])
        totals[key] = dict(counter)
    for key in ("nonzero_exits", "elapsed_ms", "check_invocations", "check_elapsed_ms"):
        totals[key] = _plus(stat[key] for stat in stats)

    # Preserve the previous graph state across checkpoint boundaries. Report only counts.
    stream, seen = [], set()
    repeats = 0
    for row in rows:
        step = row["checkpoint"]
        current = set()
        for event in pilot.read_events(directory / str(step) / "events.jsonl"):
            stream.append(event)
            if event["action"] in {"delete", "unlink", "link", "create"} and event.get("exit_code") == 0:
                seen.discard(event.get("id"))
                current.discard(event.get("id"))
            for result in event.get("results", []):
                if result.get("review"):
                    continue
                edge = result.get("id")
                if isinstance(edge, str):
                    current.add(edge)
        repeats += len(current & seen)
        seen.update(current)
    totals["graph_usage"] = pilot.graph_usage(stream)
    totals["cross_checkpoint_checked_edges"] = repeats
    return totals


def _grade(raw, step):
    if raw.get("status") != "graded" or raw.get("checkpoint") != step:
        return None
    grade = {key: raw.get(key) for key in ("strict", "iso", "core")}
    if any(type(value) is not bool for value in grade.values()):
        return None
    for band in BANDS:
        data = raw.get(band)
        if not isinstance(data, dict):
            return None
        counts = {key: _count(data.get(key)) for key in ("passed", "failed", "total")}
        if None in counts.values() or counts["passed"] + counts["failed"] != counts["total"]:
            return None
        grade[band] = counts
    if not grade["current"]["total"] or any(
        grade["total"][k] != grade["current"][k] + grade["regression"][k] for k in grade["total"]
    ):
        return None
    return grade


def _cases(raw, grade):
    ids = raw.get("case_ids")
    if not isinstance(ids, dict):
        return None
    groups = []
    for key in ("passed", "failed"):
        values = ids.get(key)
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            return None
        group = set(values)
        if len(group) != len(values) or len(group) != grade["total"][key]:
            return None
        groups.append(group)
    return None if groups[0] & groups[1] else groups


def _checkpoint(directory, step, treatment):
    run = _object(directory / "run.json")
    raw = _object(directory / "grade.json")
    grade = _grade(raw, step)
    exit_code = run.get("exit_code")
    if not (directory / "run.json").is_file():
        state = "running" if (directory / "agent.jsonl").is_file() else "pending"
    elif type(exit_code) is not int or exit_code != 0:
        state = "agent_failed"
    elif not (directory / "grade.json").is_file():
        state = "awaiting_grade"
    else:
        state = "graded" if grade else "infra_invalid"
    row = dict(checkpoint=step, status=state, grade=grade if state == "graded" else None,
               elapsed_seconds=_seconds(run.get("elapsed_seconds")),
               grading_seconds=_seconds(raw.get("duration_seconds")),
               usage=_usage(directory / "agent.jsonl", run) if state != "pending" else None,
               observed_relcheck=_observed(directory / "events.jsonl") if treatment else None)
    return row, _cases(raw, grade) if state == "graded" else None


def _transitions(previous, current, grade):
    """Require matching identities for all scored historical cases."""
    if previous is None or current is None:
        return None, None
    old_pass, old_fail = previous
    new_pass, new_fail = current
    shared = (old_pass | old_fail) & (new_pass | new_fail)
    if not shared or len(shared) != grade["regression"]["total"]:
        return None, None
    return len(old_pass & new_fail), len(old_fail & new_pass)


def paired_cases(treatment, control, steps):
    """Compare the same cases, including only shared prior successes for retention."""
    previous, shared_pass = set(), set()
    pairs = []
    for step in steps:
        groups = []
        for directory in (treatment, control):
            raw = _object(Path(directory) / str(step) / "grade.json")
            grade = _grade(raw, step)
            cases = _cases(raw, grade) if grade else None
            if cases is None:
                return None
            groups.append(cases)
        (tool, tool_failed), (base, base_failed) = groups
        scored = tool | tool_failed
        if scored != base | base_failed or len(previous & scored) != grade["regression"]["total"]:
            return None

        def split(pool):
            return dict(total=len(pool), both=len(pool & tool & base),
                        relcheck_only=len(pool & tool & base_failed),
                        baseline_only=len(pool & base & tool_failed),
                        neither=len(pool & tool_failed & base_failed))

        pairs.append(dict(checkpoint=step, all=split(scored), current=split(scored - previous),
                          retained_from_both=split(shared_pass & scored),
                          retired=len(previous - scored)))
        previous, shared_pass = scored, tool & base
    return pairs


def _arm(directory, treatment, steps):
    rows = []
    passed, lost = set(), set()
    previous = None
    for step in steps:
        row, groups = _checkpoint(directory / str(step), step, treatment)
        row["previous_pass_now_failed"], row["previous_fail_now_passed"] = _transitions(
            previous, groups, row["grade"])
        previous = groups
        if groups is None or lost is None:
            lost = None
            row["prior_pass_now_failed"] = None
        else:
            new, failed = groups
            row["prior_pass_now_failed"] = len(passed & failed)
            lost.update(passed & failed)
            passed.update(new)
        rows.append(row)
    n = sum(row["status"] == "graded" for row in rows)
    arm = dict(graded=n, checkpoints=rows, totals=None)
    if n == len(steps):
        totals = {key: sum(row["grade"][key] for row in rows) for key in ("strict", "iso", "core")}
        for band in BANDS:
            for key in ("passed", "failed", "total"):
                totals[f"{band}_{key}"] = sum(row["grade"][band][key] for row in rows)
        totals["unique_prior_pass_now_failed"] = len(lost) if lost is not None else None
        for key in ("previous_pass_now_failed", "previous_fail_now_passed"):
            totals[key] = _plus(row[key] for row in rows[1:])
        for key in ("elapsed_seconds", "grading_seconds"):
            totals[key] = _plus(row[key] for row in rows)
        for key in COUNTERS:
            totals[key] = _plus(row["usage"][key] if row["usage"]["complete"] else None for row in rows)
        arm["totals"] = totals
        if treatment:
            arm["observed_relcheck"] = _tool_totals(directory, rows)
    return arm


def difference(treatment, baseline):
    if not treatment or not baseline:
        return None
    return {key: round(value - baseline[key], 3) if None not in (value, baseline[key]) else None
            for key, value in treatment.items()}


def summarize(root):
    problem, steps = _workload(root)
    arms = {arm: _arm(Path(root) / arm, arm == "relcheck", steps) for arm in ARMS}
    treatment, baseline = arms["relcheck"]["totals"], arms["baseline"]["totals"]
    delta = difference(treatment, baseline)
    pairs = paired_cases(Path(root) / "relcheck", Path(root) / "baseline", steps) if delta else None
    return dict(problem=problem, arms=arms, relcheck_minus_baseline=delta,
                paired_cases=pairs,
                adoption=_adoption([row["observed_relcheck"] for row in arms["relcheck"]["checkpoints"]]))


def _fmt(value):
    if value is None:
        return "—"
    return f"{value:,.1f}" if isinstance(value, float) else f"{value:,}"


def _ratio(grade, band):
    if not grade or not grade[band]["total"]:
        return "—"
    return f"{grade[band]['passed']}/{grade[band]['total']}"


def markdown(report):
    count = CHECKPOINTS[report["problem"]]
    states = {"pending": "未开始", "running": "记录中", "agent_failed": "做题中断",
              "awaiting_grade": "待评分", "infra_invalid": "评测异常"}
    evidence = {"unknown": "关系事件记录尚不完整。", "used": "已观察到关系变更或验证结果。",
                "setup_only": "有 CLI 操作，未观察到成功变更关系或实际验证结果。",
                "unused": f"{count} 关事件文件均为空，未观察到 RelCheck 操作。"}
    lines = [f"# SlopCodeBench · {report['problem']}", "", evidence[report["adoption"]], "",
             "| 组别 | 关 | 严格通过 | 本关测试 | 历史测试 | 曾通过现失败 | 通过→失败 | 失败→通过 | 总 token | 做题秒数 |",
             "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|"]
    arms = report["arms"]
    for arm, label in ARMS.items():
        for row in arms[arm]["checkpoints"]:
            grade, usage = row["grade"], row["usage"]
            result = ("是" if grade["strict"] else "否") if grade else states[row["status"]]
            tokens = usage["total_tokens"] if usage and usage["complete"] else None
            lines.append(f"| {label} | {row['checkpoint']} | {result} | {_ratio(grade, 'current')} "
                         f"| {_ratio(grade, 'regression')} | {_fmt(row['prior_pass_now_failed'])} "
                         f"| {_fmt(row.get('previous_pass_now_failed'))} | {_fmt(row.get('previous_fail_now_passed'))} "
                         f"| {_fmt(tokens)} | {_fmt(row['elapsed_seconds'])} |")
    delta = report["relcheck_minus_baseline"]
    if any(arm["totals"] for arm in arms.values()):
        lines.extend(["", f"| {count} 关合计 | 工具组 | 普通组 | 工具组减普通组 |", "|---|---:|---:|---:|"])
        for key, title in (("strict", "严格通过关数"), ("iso", "仅计本关时通过的关数"),
                           ("unique_prior_pass_now_failed", "曾通过后失败的用例数（去重）"),
                           ("previous_pass_now_failed", "相邻关通过→失败（次）"),
                           ("previous_fail_now_passed", "相邻关失败→通过（次）"),
                           ("input_tokens", "输入 token"), ("cached_input_tokens", "缓存输入"),
                           ("uncached_input_tokens", "未缓存输入"), ("output_tokens", "输出 token"),
                           ("reasoning_output_tokens", "其中推理 token"), ("total_tokens", "总 token"),
                           ("model_calls", "模型调用"), ("turns", "CLI 完成轮数"),
                           ("tool_calls", "工具调用"), ("tool_failures", "工具失败"),
                           ("elapsed_seconds", "做题秒数"), ("grading_seconds", "评分秒数")):
            fields = [_fmt((arms[arm]["totals"] or {}).get(key)) for arm in ARMS]
            fields.append(_fmt((delta or {}).get(key)))
            lines.append(f"| {title} | " + " | ".join(fields) + " |")
    stats = arms["relcheck"].get("observed_relcheck")
    if stats:
        edits = stats["successful_mutations"]
        checks = stats["checks"]
        if report["adoption"] == "setup_only":
            actions = stats["actions"]
            lines.extend(["", f"收到 {sum(actions.values())} 次 CLI 操作记录，"
                          f"其中查询列表 {actions.get('list', 0)} 次，初始化 {actions.get('init', 0)} 次。"
                          f"共 {stats['nonzero_exits']} 次以非零状态退出，"
                          f"{stats['graph_usage']['empty_checks']} 次增量检查未选中关系。"])
        lines.extend(["", f"成功建立 {edits['create']} 条，更新 {edits['update']} 次，"
                      f"删除 {edits['delete']} 次。共调用检查 {stats['check_invocations']} 次，"
                      f"耗时 {stats['check_elapsed_ms']} 毫秒，产生 {sum(checks.values())} 条结果，"
                      f"其中明确失败 {checks.get('fail', 0)} 条。"
                      f"跨关重复验证 {stats['cross_checkpoint_checked_edges']} 条次，同一关同一关系只计一次。"])
        phases = stats["graph_usage"]["phases"]
        reviews = sum(n for kind, n in phases.items() if kind.startswith("review_"))
        if reviews:
            lines.append(f"其中 {reviews} 条为设计复核提醒，{phases.get('review_changed', 0)} 条由片段修改触发。"
                         "提醒没有自动判定，不计入跨关重复验证。")
    lines.extend(["", "严格通过要求本关与历史测试全部通过。曾通过现失败按同一用例的历史记录统计。"
                  "箭头只比较相邻两关的同一用例，持续失败不重复计入变化。"
                  "总 token 为输入加输出，缓存和推理部分已包含。缺失或不适用记作 —，未核实单价，费用留空。"])
    return "\n".join(lines) + "\n"


def write_report(root):
    root = Path(root)
    report = summarize(root)
    for filename, content in (("report.json", json.dumps(report, indent=2, allow_nan=False) + "\n"),
                              ("report.md", markdown(report))):
        with NamedTemporaryFile(dir=root, mode="w", encoding="utf-8", delete=False) as stream:
            stream.write(content)
        Path(stream.name).replace(root / filename)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="pair directory containing relcheck/ and baseline/")
    write_report(parser.parse_args().root)
