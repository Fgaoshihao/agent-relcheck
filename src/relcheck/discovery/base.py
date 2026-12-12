"""Discovery interface: find edges. WP9a implements it."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from relcheck.model import Edge, File, Graph, Section


class Discoverer(ABC):
    @abstractmethod
    def discover(self, repo_root: Path, files: list[File], graph: Graph) -> tuple[list[Section], list[Edge]]:
        """Return NEW sections and edges only (ids unique against `graph`); never mutate `graph`."""
