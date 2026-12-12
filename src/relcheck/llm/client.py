"""LLM interface: one provider per setup. WP7 implements providers; others only call this."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class Verdict:
    ok: bool
    confidence: float              # 0..1
    explanation: str = ""


class LLMClient(ABC):
    @abstractmethod
    def complete(self, prompt: str, system: str = "") -> str:
        """Plain text completion."""

    @abstractmethod
    def judge(self, question: str, evidence: str) -> Verdict:
        """Ask a yes/no question with a confidence; parse the model's JSON reply."""
