"""Agent report: the short, terminal-friendly list of failed checks, plus a JSON form for tools."""
from __future__ import annotations

import json
from typing import Iterable, Optional

from relcheck.model import FileDiff, Graph, Result, Section, Status

LOCATION_LIMIT = 3


def untriggered_changes(diffs: list[FileDiff], new_views: list[str], omitted: int = 0) -> list[str]:
    """Show a few changed locations, never infer relationships from co-edits."""
    if not diffs and not new_views:
        return []

    def display(path: str) -> str:
        escaped = json.dumps(path, ensure_ascii=False)[1:-1]
        return escaped if len(escaped) <= 96 else "…" + escaped[-95:]

    locations = []
    for diff in diffs[:LOCATION_LIMIT]:
        path = display(diff.path)
        hunk = next((h for h in diff.hunks if h.new_count), None)
        if hunk:
            end = hunk.new_start + hunk.new_count - 1
            path += f":{hunk.new_start}" + (f"-{end}" if hunk.new_count > 1 else "")
        elif not diff.binary_changed:
            path += " (deletion)"
        locations.append(path)
    locations.extend(display(v) + " (new)" for v in new_views[:LOCATION_LIMIT - len(locations)])
    remaining = len(diffs) + len(new_views) + omitted - len(locations)
    if remaining:
        locations.append(f"+{remaining} more")
    return ["Changes without a graph trigger: " + ", ".join(locations)]


def _location(section: Optional[Section], fallback: str) -> str:
    if section is None:
        return fallback
    start, end = section.lines
    span = f"{start}" if start == end else f"{start}-{end}"
    return f"{section.file}:{span}"


def _target(section: Optional[Section]) -> str:
    if section is None or not section.symbol:
        return ""
    return f" ({section.symbol.split('::')[-1]})"


def format_agent_report(results: Iterable[Result], graph: Optional[Graph] = None) -> str:
    """One block per FAIL, then a summary line. Commit is blocked when there is a FAIL."""
    results = list(results)
    if not results:
        if not graph or not graph.edges:
            return "No graph checks ran. No graph relationships registered.\n"
        return f"No graph checks ran. 0 of {len(graph.edges)} triggered.\n"
    failed = [r for r in results if r.status is Status.FAIL]
    passed = sum(1 for r in results if r.status is Status.PASS)
    lines: list[str] = []

    for r in failed:
        edge = next((e for e in (graph.edges if graph else []) if e.id == r.edge_id), None)
        kind = f" [{edge.kind}]" if edge else ""
        src = dst = None
        if edge and graph:
            src, dst = graph.section(edge.from_), graph.section(edge.to)
        head = f"FAIL {r.edge_id}{kind} {_location(src, '?')} -> {_location(dst, '?')}{_target(dst)}"
        lines.append(head)
        if r.expected is not None:
            lines.append(f"  expected: {r.expected}")
        if r.actual is not None:
            lines.append(f"  actual:   {r.actual}")
        if r.message:
            lines.append(f"  message:  {r.message}")
        if r.check:
            lines.append(f"  check:    {r.check}")
        if r.hint:
            lines.append(f"  hint:     {r.hint}")
        lines.append("")

    hits = sum(r.evidence.get("judge_cache") == "hit" for r in results)
    if graph and passed and not failed:
        ids = ["graph:" + r.edge_id for r in results if r.status is Status.PASS]
        lines.append("PASS " + ", ".join(ids[:4]) + (f" (+{passed - 4} more)" if passed > 4 else ""))
    for status in (Status.ERROR, Status.NEEDS_HUMAN, Status.WARN):
        ids = [r.edge_id for r in results if r.status is status and not r.evidence.get("review")]
        if ids:
            lines.append(f"{status.value.upper()} ({len(ids)}) " + ", ".join(ids[:4]))
    for r in results:
        if r.evidence.get("review"):
            lines.append(f"REVIEW graph:{r.edge_id} (no verdict) {r.message}")
            lines.append("  " + " ".join(r.hint.split()))
        if r.evidence.get("no_tests"):
            lines.append(f"  graph:{r.edge_id} {r.message} {r.hint}")
    if hits:
        lines.append(f"Reused LLM verdicts: {hits}.")
    if failed:
        lines.append(f"{len(failed)} failed, {passed} passed. Commit blocked.")
    elif passed:
        lines.append(f"{passed} passed.")
    return "\n".join(lines) + "\n"


def to_json(results: Iterable[Result]) -> str:
    """Machine-readable form for `relcheck check --json`."""
    items = []
    for r in results:
        items.append({
            "edge": r.edge_id,
            "status": r.status.value,
            "message": r.message,
            "expected": r.expected,
            "actual": r.actual,
            "check": r.check,
            "hint": r.hint,
            "confidence": r.confidence,
        })
        if "judge_cache" in r.evidence:
            items[-1]["judge_cache"] = r.evidence["judge_cache"]
        if r.evidence.get("review"):
            items[-1]["review"] = True
            items[-1]["changed"] = r.evidence["changed"]
            items[-1]["missing"] = r.evidence["missing"]
    return json.dumps(items, indent=2, ensure_ascii=False)
