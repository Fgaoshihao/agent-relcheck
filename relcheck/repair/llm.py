"""LLM repair for orphaned sections: pick the best match among candidate sections."""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path
from typing import Optional

from relcheck.llm.client import LLMClient, get_client
from relcheck.model import Config, Edge, Section
from relcheck.repair.base import Repair, Repairer

MAX_CANDIDATES = 5

SYSTEM = (
    "You relocate a piece of a file that was moved or rewritten. You get the old text and a "
    "numbered list of candidate passages from the new file. Reply with one JSON object only: "
    '{"candidate": <number, or null if none matches>, "confidence": <0..1, how sure you are>, '
    '"explanation": "<short>"}.'
)


def candidates(lines: list[str], old_text: str, limit: int = MAX_CANDIDATES) -> list[tuple[int, int]]:
    """Cheap filter: windows of the new file, sized like the old text, ranked by similarity.
    Returns non-overlapping 1-based inclusive ranges, best first."""
    old = [ln.strip() for ln in old_text.strip("\n").split("\n")]
    n = max(1, len(old))
    if not lines:
        return []
    old_blob = "\n".join(old)
    scored = []
    for size in sorted({max(1, n - 1), n, n + 1}):
        for i in range(0, max(1, len(lines) - size + 1)):
            blob = "\n".join(ln.strip() for ln in lines[i:i + size])
            if not blob.strip():
                continue
            scored.append((difflib.SequenceMatcher(None, old_blob, blob).ratio(), i + 1, min(i + size, len(lines))))
    scored.sort(key=lambda t: (-t[0], t[1]))
    chosen: list[tuple[int, int]] = []
    for _, a, b in scored:
        if all(b < c or a > d for c, d in chosen):
            chosen.append((a, b))
        if len(chosen) >= limit:
            break
    return chosen


def parse_choice(reply: str) -> tuple[Optional[int], float]:
    """Parse the model reply to (candidate number or None, confidence). Raises ValueError."""
    m = re.search(r"\{.*\}", reply, re.S)
    if not m:
        raise ValueError(f"no JSON in reply: {reply[:200]!r}")
    d = json.loads(m.group(0))
    cand = d.get("candidate")
    cand = None if cand in (None, "null", "") else int(cand)
    conf = min(1.0, max(0.0, float(d.get("confidence", 0.0))))
    return cand, conf


class LLMRepairer(Repairer):
    """Implicit edges, or when code found nothing. The caller applies the confidence threshold.

    Pass `client` (tests) or `config` (a client is built with `get_client`).
    """

    def __init__(self, client: Optional[LLMClient] = None, config: Optional[Config] = None):
        self._client = client
        self._config = config

    def repair(self, repo_root: Path, orphan: Section, edge: Edge, old_text: str) -> Optional[Repair]:
        try:
            text = (Path(repo_root) / orphan.file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        lines = text.replace("\r\n", "\n").split("\n")
        ranges = candidates(lines, old_text)
        if not ranges:
            return None
        client = self._client or get_client((self._config or Config()).llm)
        listing = "\n\n".join(
            f"[{i}] lines {a}-{b}:\n" + "\n".join(lines[a - 1:b]) for i, (a, b) in enumerate(ranges, 1))
        prompt = (f"Relationship kind: {edge.kind.value}\n"
                  f"Old text ({orphan.file}, lines {orphan.lines[0]}-{orphan.lines[1]}):\n{old_text}\n\n"
                  f"Candidates in the new file:\n{listing}\n")
        cand, conf = parse_choice(client.complete(prompt, system=SYSTEM))
        if cand is None or not 1 <= cand <= len(ranges):
            return None
        return Repair(orphan.id, ranges[cand - 1], confidence=conf, method="llm")
