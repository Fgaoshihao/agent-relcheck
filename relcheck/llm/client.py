"""LLM interface: one provider per setup. WP7 implements providers; others only call this."""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass

from relcheck.model import LLMConfig


@dataclass
class Verdict:
    ok: bool
    confidence: float              # 0..1
    explanation: str = ""


def validate_verdict(v: Verdict) -> Verdict:
    if (type(v.ok) is not bool or type(v.confidence) not in (float, int)
            or not 0 <= v.confidence <= 1 or not isinstance(v.explanation, str)):
        raise ValueError("invalid judge verdict")
    return v


class LLMClient(ABC):
    def judge_cache_identity(self) -> tuple[str, ...] | None:
        """Opt in with stable provider, model and prompt settings. Never include secrets."""
        return None

    @abstractmethod
    def complete(self, prompt: str, system: str = "") -> str:
        """Plain text completion."""

    @abstractmethod
    def judge(self, question: str, evidence: str) -> Verdict:
        """Ask a yes/no question with a confidence; parse the model's JSON reply."""


def parse_verdict(text: str) -> Verdict:
    """Parse a model reply into a Verdict. Tolerates code fences and surrounding prose.

    Expected JSON: {"ok": bool, "confidence": 0..1, "explanation": str}.
    Raises ValueError if no usable JSON object is found.
    """
    import json
    import re

    candidates = [text.strip()]
    candidates += re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        candidates.append(m.group(0))
    for c in candidates:
        try:
            d = json.loads(c)
        except ValueError:
            continue
        if isinstance(d, dict) and "ok" in d:
            ok = d["ok"]
            if isinstance(ok, str):
                value = ok.strip().lower()
                if value not in {"true", "yes", "ok", "pass", "false", "no", "fail"}:
                    continue
                ok = value in {"true", "yes", "ok", "pass"}
            if type(ok) is not bool:
                continue
            try:
                conf = float(d.get("confidence", 0.0))
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(conf) or not isinstance(d.get("explanation", ""), str):
                continue
            return Verdict(ok, min(1.0, max(0.0, conf)), d.get("explanation", ""))
    raise ValueError(f"no JSON verdict in model reply: {text[:200]!r}")


JUDGE_SYSTEM = (
    "You are a strict reviewer of relationships between files. Answer the question using only "
    "the evidence. Reply with a single JSON object and nothing else: "
    '{"ok": true|false, "confidence": <number 0..1, how sure you are>, "explanation": "<one or two sentences>"}.'
)


def judge_prompt(question: str, evidence: str) -> str:
    return f"Question: {question}\n\nEvidence:\n{evidence}\n"


class BaseClient(LLMClient):
    """Shared judge() on top of complete()."""

    def judge(self, question: str, evidence: str) -> Verdict:
        prompt = judge_prompt(question, evidence)
        reply = self.complete(prompt, system=JUDGE_SYSTEM)
        try:
            return parse_verdict(reply)
        except ValueError:
            # One retry: ask again for strict JSON.
            reply = self.complete(prompt + "\nReply with the JSON object only.", system=JUDGE_SYSTEM)
            return parse_verdict(reply)


def get_client(config: LLMConfig) -> LLMClient:
    """Build the one configured provider. Checks, discovery and repair call it.

    Raises ValueError for a missing/unknown provider or unsupported mode.
    """
    from relcheck.llm.providers import build_client

    return build_client(config)
