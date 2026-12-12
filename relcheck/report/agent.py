"""Agent report: the short, terminal-friendly list of failed checks, plus a JSON form for tools."""
from __future__ import annotations

import json
from typing import Iterable, Optional

from relcheck.model import Graph, Result, Section, Status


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

    if failed:
        lines.append(f"{len(failed)} failed, {passed} passed. Commit blocked.")
    else:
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
    return json.dumps(items, indent=2, ensure_ascii=False)
