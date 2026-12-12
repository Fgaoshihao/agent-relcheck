"""Discovery interface: find edges. WP9a implements it."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from relcheck.model import Edge, File, Graph, Section


class Discoverer(ABC):
    @abstractmethod
    def discover(self, repo_root: Path, files: list[File], graph: Graph) -> tuple[list[Section], list[Edge]]:
        """Return NEW sections and edges only (ids unique against `graph`); never mutate `graph`."""


class Collector:
    """Allocates ids and reuses sections/edges already in the graph, so a discoverer only
    returns what is new. Shared by the three discoverers."""

    def __init__(self, graph: Graph):
        self.graph = graph
        self.sections: list[Section] = []
        self.edges: list[Edge] = []
        self._used = {x.id for x in (*graph.sections, *graph.edges)}
        self._sec = {(s.file, s.lines): s for s in graph.sections}
        self._sym = {(s.file, s.symbol): s for s in graph.sections if s.symbol}
        self._edges = {(e.from_, e.to, e.kind, e.check.type, e.check.spec) for e in graph.edges}

    def _next(self, prefix: str) -> str:
        n = 1
        while f"{prefix}{n}" in self._used:
            n += 1
        self._used.add(f"{prefix}{n}")
        return f"{prefix}{n}"

    def section(self, file: str, lines: tuple[int, int], symbol: str | None = None) -> Section:
        found = self._sym.get((file, symbol)) if symbol else None
        found = found or self._sec.get((file, lines))
        if found:
            return found
        s = Section(self._next("s"), file, lines, symbol)
        self._sec[(file, lines)] = s
        if symbol:
            self._sym[(file, symbol)] = s
        self.sections.append(s)
        return s

    def edge(self, frm: Section, to: Section, kind, nature, source, check) -> Edge | None:
        key = (frm.id, to.id, kind, check.type, check.spec)
        if frm.id == to.id or key in self._edges:
            return None
        self._edges.add(key)
        e = Edge(self._next("e"), frm.id, to.id, kind, nature, source, check)
        self.edges.append(e)
        return e


def read_lines(repo_root: Path, view: str) -> list[str]:
    try:
        return (Path(repo_root) / view).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
