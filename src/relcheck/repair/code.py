"""Code repair for orphaned sections: find them again by symbol or by exact text."""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Optional

from relcheck.model import Edge, Section
from relcheck.repair.base import Repair, Repairer


def _read_lines(path: Path) -> Optional[list[str]]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return text.replace("\r\n", "\n").split("\n")


def find_symbol(source: str, symbol: str) -> Optional[tuple[int, int]]:
    """Line range of a function/class named by `symbol` ("mod::Class.func", "mod::func", "func").

    Returns None if the source does not parse, or the name is missing or ambiguous.
    """
    name = symbol.split("::")[-1]
    path = name.split(".")
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    found: list[ast.AST] = []

    def walk(node: ast.AST, prefix: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                full = prefix + [child.name]
                if full == path:
                    found.append(child)
                walk(child, full)
            else:
                walk(child, prefix)

    walk(tree, [])
    if len(found) != 1:
        return None
    node = found[0]
    start = min([node.lineno] + [d.lineno for d in node.decorator_list])  # type: ignore[attr-defined]
    return start, node.end_lineno or node.lineno  # type: ignore[attr-defined]


def find_text(lines: list[str], old_text: str) -> Optional[tuple[int, int]]:
    """Range of the single place where `old_text` occurs (compared line by line, ignoring
    surrounding whitespace and blank edges). None if absent or ambiguous."""
    needle = [ln.strip() for ln in old_text.replace("\r\n", "\n").split("\n")]
    while needle and not needle[0]:
        needle.pop(0)
    while needle and not needle[-1]:
        needle.pop()
    if not needle:
        return None
    hay = [ln.strip() for ln in lines]
    n = len(needle)
    hits = [i for i in range(len(hay) - n + 1) if hay[i:i + n] == needle]
    if len(hits) != 1:
        return None
    return hits[0] + 1, hits[0] + n


class CodeRepairer(Repairer):
    """Explicit edges: look for the symbol (Python AST), then for the exact old text.

    Searches the orphan's own file first, then `extra_files` (repo-relative paths) in case the
    section moved. Confidence is always 1.0, since a match is exact.
    """

    def __init__(self, extra_files: Optional[list[str]] = None):
        self.extra_files = extra_files or []

    def repair(self, repo_root: Path, orphan: Section, edge: Edge, old_text: str) -> Optional[Repair]:
        for rel in [orphan.file] + [f for f in self.extra_files if f != orphan.file]:
            lines = _read_lines(Path(repo_root) / rel)
            if lines is None:
                continue
            rng = None
            if orphan.symbol and rel.endswith(".py"):
                rng = find_symbol("\n".join(lines), orphan.symbol)
            if rng is None:
                rng = find_text(lines, old_text)
            if rng is not None:
                return Repair(orphan.id, rng, file=None if rel == orphan.file else rel,
                              confidence=1.0, method="code")
        return None
