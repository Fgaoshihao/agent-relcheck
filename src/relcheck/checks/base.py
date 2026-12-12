"""Check interface: run the check attached to an edge. WP5, WP6, WP7 implement it."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from relcheck.model import Config, Edge, Result, Section


@dataclass
class CheckContext:
    repo_root: Path
    config: Config
    from_section: Section
    to_section: Section
    old_text: dict[str, str]       # section id -> text at baseline (for static / LLM comparison)
    new_text: dict[str, str]       # section id -> current text


class CheckRunner(ABC):
    @abstractmethod
    def run(self, edge: Edge, ctx: CheckContext) -> Result:
        """Run edge.check. Must not raise: a crash becomes Result(status=ERROR).

        Return FAIL on failure even if the check is non-blocking (the engine downgrades).
        The LLM runner returns WARN instead of FAIL below `config.llm.confidence_threshold`.
        """
