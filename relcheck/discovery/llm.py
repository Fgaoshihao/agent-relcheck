"""LLM discovery (WP9a): implicit edges between prose sections.

1. Split non-code text files (docs, markup, office XML text parts are skipped) into
   paragraph sections.
2. A cheap filter keeps only pairs from different files that share enough distinctive terms.
3. The LLM confirms each pair and proposes a check. Accepted only at or above
   `llm.confidence_threshold`. Calls are capped by `max_pairs`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from relcheck.discovery.base import Collector, Discoverer, read_lines
from relcheck.model import Check, CheckType, Config, Kind, LLMConfig, Nature, Source

PROSE_SUFFIXES = (".md", ".txt", ".rst", ".html", ".htm")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
_STOP = {"this", "that", "with", "from", "have", "will", "must", "should", "which", "when", "then",
         "than", "they", "their", "there", "these", "those", "into", "also", "each", "only", "more"}

SYSTEM = (
    "You find dependencies between two pieces of project text: if one changes, the other may "
    "need to change too. Reply with one JSON object only: "
    '{"related": true|false, "confidence": <0..1>, "kind": "<one of: %s>", '
    '"check": "<one-sentence rubric: what must still hold between A and B>"}.'
) % ", ".join(k.value for k in Kind)


@dataclass
class _Para:
    file: str
    lines: tuple[int, int]
    text: str
    terms: frozenset


def _terms(text: str) -> frozenset:
    return frozenset(w.lower() for w in _WORD.findall(text) if w.lower() not in _STOP)


def paragraphs(file: str, lines: list[str]) -> list[_Para]:
    out, start, buf = [], None, []
    for i, ln in enumerate(lines + [""], 1):
        if ln.strip():
            if start is None:
                start = i
            buf.append(ln)
        elif start is not None:
            text = "\n".join(buf)
            out.append(_Para(file, (start, i - 1), text, _terms(text)))
            start, buf = None, []
    return out


def parse_proposal(reply: str) -> dict | None:
    for cand in [reply.strip(), *(re.findall(r"\{.*\}", reply, re.S))]:
        try:
            d = json.loads(cand)
        except ValueError:
            continue
        if isinstance(d, dict) and "related" in d:
            return d
    return None


class LlmDiscoverer(Discoverer):
    def __init__(self, client, config: Config | None = None, min_shared: int = 3, max_pairs: int = 20):
        self.client = client
        self.threshold = (config.llm if config else LLMConfig()).confidence_threshold
        self.min_shared = min_shared
        self.max_pairs = max_pairs

    def candidates(self, repo_root: Path, files) -> list[tuple[_Para, _Para, int]]:
        paras: list[_Para] = []
        for f in files:
            if f.adapter in ("text", "markup") and f.path.lower().endswith(PROSE_SUFFIXES) and f.views:
                paras += paragraphs(f.views[0], read_lines(repo_root, f.views[0]))
        pairs = []
        for i, a in enumerate(paras):
            for b in paras[i + 1:]:
                if a.file != b.file:
                    shared = len(a.terms & b.terms)
                    if shared >= self.min_shared:
                        pairs.append((a, b, shared))
        pairs.sort(key=lambda t: -t[2])
        return pairs[: self.max_pairs]

    def discover(self, repo_root, files, graph):
        c = Collector(graph)
        for a, b, _ in self.candidates(repo_root, files):
            prompt = f"A ({a.file}):\n{a.text}\n\nB ({b.file}):\n{b.text}\n"
            try:
                d = parse_proposal(self.client.complete(prompt, system=SYSTEM))
            except Exception:  # a failing provider must not break discovery
                continue
            if not d or d.get("related") is not True:
                continue
            try:
                conf = float(d.get("confidence", 0))
            except (TypeError, ValueError):
                conf = 0.0
            try:
                kind = Kind(d.get("kind", "docs"))
            except ValueError:
                kind = Kind.DOCS
            rubric = str(d.get("check") or "").strip()
            if conf < self.threshold or not rubric:
                continue
            c.edge(c.section(a.file, a.lines), c.section(b.file, b.lines), kind, Nature.IMPLICIT,
                   Source.LLM, Check(CheckType.LLM, rubric))
        return c.sections, c.edges
