"""Render a single evidence record as text or JSON."""

import json
from pathlib import Path
import shlex
import sys


LABELS = {"pass": "通过", "fail": "失败", "error": "运行错误", "review": "待复核"}


def summarize(report):
    counts = dict.fromkeys(LABELS, 0)
    if "graph" in report:
        counts["warn"] = 0
    for row in report["results"]:
        counts[row["status"]] += 1
    if report.get("error"):
        counts["error"] += 1
    report["summary"] = counts
    if counts["error"]:
        return 2
    if counts["fail"] or counts["review"] or report["reviews"]:
        return 1
    return 0


def _value(check, variant, marker):
    observation = check[variant]
    if "error" in observation:
        return "运行错误"
    title = observation["value"].replace(marker, "{marker}")
    return f"{title!r}（{observation['marker_count']} 次）"


def _total(report):
    total = "，".join(f"{LABELS.get(k, '警告')} {v}" for k, v in report["summary"].items())
    return f"{total}   退出码 {report['exit_code']}"


def _clip(text, limit=160):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def render_brief(report):
    """Keep the full evidence in JSON and show only actionable failures here."""
    lines = []
    reruns = {}
    if report.get("error"):
        lines.append("[运行错误] " + _clip(report["error"]))
    elif not report["results"]:
        lines.append("没有需要运行的关系。")
    for row in report["results"]:
        if row["status"] == "pass":
            continue
        reasons = _clip("、".join(row["reasons"]), 96)
        lines.append(f"[{LABELS.get(row['status'], '警告')}] {row['id']}  触发 {reasons}")
        if row.get("probe") == "review" and row["status"] == "warn":
            # Preserve the question even when the locations fill the brief line.
            lines.append("  " + _clip(row["evidence"]["message"]))
            lines.append("  请结合需求判断（无自动结论） " + " ".join(row["check"].split()))
            continue
        review = report["reviews"].get(row["id"])
        if review and review not in row["reasons"]:
            lines.append("  需复核 " + _clip(review))
        if row["issues"]:
            lines.append("  " + _clip("、".join(i["message"] for i in row["issues"])))
        for i, check in enumerate(row["checks"], 1):
            if check["status"] == "fail":
                actual = _value(check, "modified", row["marker"])
                lines.append(f"  场景 {i} 预期标记 {check['expected']} 次，实际 {_clip(actual)}")
                break
        cmd = row.get("command")
        if cmd and cmd["returncode"]:
            if row["status"] == "error":
                detail = (cmd.get("stderr") or "").rstrip().split("\n")[-1]
            else:
                detail = cmd.get("stdout") or cmd.get("stderr") or ""
            lines.append(f"  预期退出 0，实际 {cmd['returncode']}  {_clip(detail)}".rstrip())
        reruns[row["rerun"]] = None
    lines.extend("复跑  " + command for command in reruns)
    if report.get("graph", {}).get("report"):
        lines.append(report["graph"]["report"])
    lines.append(_total(report))
    return "\n".join(lines)


def render(report):
    mode = {"staged": "暂存区", "worktree": "工作区"}[report["mode"]]
    lines = [f"relcheck · {mode} · {report['config']}"]
    if report.get("error"):
        lines.append(f"[运行错误] {report['error']}")
    if "graph" in report:
        lines.extend(report["graph"]["notes"])
        if report["graph"]["report"]:
            lines.append(report["graph"]["report"])
    for change in report["changes"]:
        lines.append(f"[变更] {change}")
    if report["unmapped"]:
        lines.append("[未映射，回退全量] " + "、".join(report["unmapped"]))
    for name, reasons in report["skipped"].items():
        lines.append(f"[跳过] {name}  " + "、".join(reasons))

    for row in report["results"]:
        lines.append(f"\n[{LABELS.get(row['status'], '警告')}] {row['id']}  {row['source']}")
        lines.append("  触发  " + "、".join(row["reasons"]))
        if row["id"] in report["reviews"] and row.get("probe"):
            lines.append("  需复核  " + report["reviews"][row["id"]])
        if "target" in row:
            if row.get("probe") == "review":
                lines.append(f"  目标  {row['target']}，需结合需求判断（无自动结论）")
            else:
                lines.append(f"  目标  {row['target']}，检查脚本 {row['check']}")
            if row["watch"]:
                lines.append("  显式监视  " + "、".join(row["watch"]))
            for link in row["dependencies"]:
                lines.append(f"  自动依赖  {' → '.join(link['path'])}（{link['node']}）")
        if "command" in row:
            cmd = row["command"]
            lines.append(f"  预期退出 0，实际 {cmd['returncode']}")
            for key in ("stdout", "stderr"):
                if cmd.get(key):
                    lines.extend("  " + line for line in cmd[key].strip().splitlines())
        wheel = row.get("wheel", {})
        if "modified" in wheel:
            presence = ["有" if wheel[key] else "无" for key in ("baseline", "modified")]
            lines.append(f"  wheel  {wheel['member']}  原版{presence[0]}，改动版{presence[1]}")
        for i, check in enumerate(row["checks"], 1):
            before = _value(check, "baseline", row["marker"])
            after = _value(check, "modified", row["marker"])
            command = shlex.join(["python3", *check["argv"][1:]])
            lines.append(f"  {i}. [{LABELS[check['status']]}] {command}"
                         f" → {check['artifact']} / {check['field']}")
            lines.append(f"     预期标记 0 → {check['expected']} 次，实际 {before} → {after}")
        for issue in row["issues"]:
            lines.append("  " + issue["message"])
        lines.append("  复跑  " + row["rerun"])

    if not report["results"] and not report.get("error"):
        lines.append("没有需要运行的关系。")
    lines.append("\n" + _total(report))
    return "\n".join(lines)


def output(report, destination, *, brief=False):
    if destination:
        payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if destination == "-":
            sys.stdout.write(payload)
            return
        Path(destination).write_text(payload, encoding="utf-8")
    print(render_brief(report) if brief else render(report))
