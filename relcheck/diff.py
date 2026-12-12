"""Change mapping (WP2): diff hunks -> per-section action and shifted line range.

Rules (plan.en.md, "Change detection"). A hunk *touches* a section if it overlaps its
lines or is directly adjacent (an insertion right before/after, or a hunk ending on the
line before / starting on the line after). Touched sections are EDITED, or DELETED when
every one of their lines was removed without replacement. Untouched sections are SHIFTED
by the net line delta of the hunks above them, or SAME when that delta is 0.
Binary views: `binary_changed` makes every section of that file EDITED.
"""
from __future__ import annotations

from typing import Iterable, Optional

from .model import Action, FileDiff, Graph, Hunk, Section, SectionChange


def _old_span(h: Hunk) -> Optional[tuple[int, int]]:
    """Old lines removed/replaced by the hunk, or None for a pure insertion."""
    return (h.old_start, h.old_start + h.old_count - 1) if h.old_count > 0 else None


def _delta(h: Hunk) -> int:
    return h.new_count - h.old_count


def _touches(h: Hunk, a: int, b: int) -> bool:
    span = _old_span(h)
    if span is None:  # insertion after old line old_start
        return a - 1 <= h.old_start <= b
    return span[0] <= b + 1 and span[1] >= a - 1


def _before(h: Hunk, a: int) -> bool:
    """Hunk lies entirely above line a and does not touch it."""
    span = _old_span(h)
    return h.old_start < a - 1 if span is None else span[1] < a - 1


def _covers(h: Hunk, x: int) -> bool:
    span = _old_span(h)
    return span is not None and span[0] <= x <= span[1]


def map_section(section: Section, diff: Optional[FileDiff]) -> SectionChange:
    """Verdict for one section given the diff of its view file (None = unchanged)."""
    a, b = section.lines
    if diff is None:
        return SectionChange(section.id, Action.SAME, (a, b))
    if diff.binary_changed:
        return SectionChange(section.id, Action.EDITED, (a, b))

    hunks = sorted(diff.hunks, key=lambda h: (h.old_start, h.old_count))
    shift = sum(_delta(h) for h in hunks if _before(h, a))
    touching = [h for h in hunks if _touches(h, a, b)]

    if not touching:
        if shift == 0:
            return SectionChange(section.id, Action.SAME, (a, b))
        return SectionChange(section.id, Action.SHIFTED, (a + shift, b + shift))

    # DELETED: all lines of the section removed by hunks that add nothing.
    removed: set[int] = set()
    for h in touching:
        span = _old_span(h)
        if span and h.new_count == 0:
            removed.update(range(max(span[0], a), min(span[1], b) + 1))
    if len(removed) == b - a + 1:
        return SectionChange(section.id, Action.DELETED, None)

    # New start: a hunk covering `a` pulls the start to the hunk's new text.
    first = next((h for h in touching if _covers(h, a)), None)
    if first is not None:
        start = first.new_start if first.new_count > 0 else first.new_start + 1
    else:
        # touching hunks directly above `a` still shift it
        start = a + shift + sum(_delta(h) for h in touching if not _covers(h, a)
                                and (_old_span(h) or (h.old_start, h.old_start))[1] < a)
    # New end: a hunk covering `b` ends the section at the hunk's new text.
    last = next((h for h in reversed(touching) if _covers(h, b)), None)
    if last is not None:
        end = last.new_start + last.new_count - 1 if last.new_count > 0 else last.new_start
    else:
        # all hunks above plus touching ones that sit at or before b (not those starting at b+1)
        end = b + shift + sum(_delta(h) for h in touching
                              if (h.old_start if _old_span(h) is None else h.old_start) <= b)
    return SectionChange(section.id, Action.EDITED, (start, max(start, end)))


def map_changes(sections: Iterable[Section], diffs: Iterable[FileDiff]) -> list[SectionChange]:
    """Verdicts for all sections. `diffs` holds one FileDiff per changed view file."""
    by_path = {d.path: d for d in diffs}
    return [map_section(s, by_path.get(s.file)) for s in sections]


def apply_changes(graph: Graph, changes: Iterable[SectionChange]) -> None:
    """Record verdicts on the graph: set `change`, and move `lines` unless DELETED."""
    for c in changes:
        s = graph.section(c.section_id)
        if s is None:
            continue
        s.change = c.action
        if c.lines is not None:
            s.lines = c.lines
