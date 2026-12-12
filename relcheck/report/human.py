"""Human report: Markdown file for problems only a person can resolve, plus the terminal pointer."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Iterable

from relcheck.model import Result, Status

NEEDS_HUMAN = (Status.ERROR, Status.NEEDS_HUMAN)


def _entry(r: Result) -> list[str]:
    lines = [f"### {r.edge_id}: {r.message or r.status.value}", ""]
    lines.append(f"- Status: {r.status.value}")
    if r.confidence is not None:
        lines.append(f"- Confidence: {r.confidence:.2f}")
    if r.check:
        lines.append(f"- Check: `{r.check}`")
    if r.expected is not None:
        lines.append(f"- Expected: {r.expected}")
    if r.actual is not None:
        lines.append(f"- Actual: {r.actual}")
    if r.hint:
        lines.append(f"- Hint: {r.hint}")
    for command in r.evidence.get("resolve", []):
        lines.append(f"- Resolve: `{command}`")
    lines.append("")
    return lines


def format_human_report(results: Iterable[Result], when: datetime) -> str:
    results = list(results)
    needs = [r for r in results if r.status in NEEDS_HUMAN]
    warn = [r for r in results if r.status is Status.WARN]
    failed = [r for r in results if r.status is Status.FAIL]
    passed = sum(1 for r in results if r.status is Status.PASS)

    lines = [f"# Relcheck report, {when:%Y-%m-%d %H:%M}", "",
             f"{len(needs)} needs a human, {len(failed)} failed, {passed} passed", ""]
    lines += ["## Needs a human", ""]
    if not needs:
        lines += ["None.", ""]
    for r in needs:
        lines += _entry(r)
    lines += ["## Warnings (do not block)", ""]
    if not warn:
        lines += ["None.", ""]
    for r in warn:
        lines += _entry(r)
    return "\n".join(lines) + "\n"


def write_human_report(repo_root: Path, results: Iterable[Result],
                       when: datetime) -> tuple[Path, str]:
    """Write `.relcheck/reports/<timestamp>.md`. Returns the path and the one-line terminal pointer."""
    reports = repo_root / ".relcheck" / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    path = reports / f"{when:%Y%m%d-%H%M%S}.md"
    path.write_text(format_human_report(results, when), encoding="utf-8")
    pointer = f"Human report: {path.relative_to(repo_root).as_posix()}"
    return path, pointer
