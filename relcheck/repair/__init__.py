"""Orphan repair: code first, then LLM, then a human."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from relcheck.model import Edge, Nature, Section
from relcheck.repair.base import Repair, Repairer


@dataclass
class RepairOutcome:
    """`repair` is set when a repair was accepted; otherwise the orphan needs a human and
    the notes feed the human report (what code and the LLM found)."""
    repair: Optional[Repair] = None
    code_note: str = "not tried"
    llm_note: str = "not tried"

    @property
    def needs_human(self) -> bool:
        return self.repair is None


def attempt_repair(repo_root: Path, orphan: Section, edge: Edge, old_text: str,
                   code: Repairer, llm: Optional[Repairer], threshold: float) -> RepairOutcome:
    """Code repair first (skipped for implicit edges), then LLM; accept an LLM repair only at
    confidence >= threshold. A crashing repairer counts as "found nothing"."""
    out = RepairOutcome()
    if edge.nature is not Nature.IMPLICIT:
        try:
            r = code.repair(repo_root, orphan, edge, old_text)
        except Exception as e:
            r, out.code_note = None, f"crashed: {e}"
        else:
            out.code_note = "no matching text found" if r is None else "found"
        if r is not None:
            out.repair = r
            return out
    else:
        out.code_note = "skipped (implicit edge)"
    if llm is None:
        out.llm_note = "no LLM configured"
        return out
    try:
        r = llm.repair(repo_root, orphan, edge, old_text)
    except Exception as e:
        out.llm_note = f"crashed: {e}"
        return out
    if r is None:
        out.llm_note = "no candidate found"
    elif r.confidence < threshold:
        out.llm_note = (f"best match lines {r.new_lines[0]}-{r.new_lines[1]}, "
                        f"confidence {r.confidence:.2f} (needs {threshold:.2f})")
    else:
        out.repair = r
        out.llm_note = f"match lines {r.new_lines[0]}-{r.new_lines[1]}, confidence {r.confidence:.2f}"
    return out
