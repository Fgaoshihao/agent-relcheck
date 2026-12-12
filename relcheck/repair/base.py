"""Repair interface: relocate orphaned sections. WP9b implements it."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from relcheck.model import Edge, Section


@dataclass
class Repair:
    section_id: str
    new_lines: tuple[int, int]
    file: Optional[str] = None     # set if the section moved to another view file
    confidence: float = 1.0        # code repair: 1.0; LLM repair: its reported confidence
    method: str = "code"           # "code" | "llm"


class Repairer(ABC):
    @abstractmethod
    def repair(self, repo_root: Path, orphan: Section, edge: Edge, old_text: str) -> Optional[Repair]:
        """Return a Repair, or None if no candidate. Caller applies the confidence threshold."""
