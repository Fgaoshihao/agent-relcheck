"""Markup adapter (.html, .htm, .xml, .svg).

Formatted files are read in place. Minified files (any line over MINIFIED_LINE_LENGTH
characters) get a pretty-printed copy in the mirror with one tag per line, so that
diff hunks map to elements instead of one giant line.
"""
from __future__ import annotations

import re
from pathlib import Path

from relcheck.adapters.base import Adapter
from relcheck.model import File

MARKUP_EXTENSIONS = frozenset({".html", ".htm", ".xml", ".svg"})
MINIFIED_LINE_LENGTH = 200
_TAG_BOUNDARY = re.compile(r">\s*<")


def is_minified(text: str) -> bool:
    return any(len(line) > MINIFIED_LINE_LENGTH for line in text.splitlines())


def pretty_print(text: str) -> str:
    """Put each tag on its own line. Leaves text content between tags untouched."""
    lines = _TAG_BOUNDARY.sub(">\n<", text).splitlines()
    return "\n".join(line.strip() for line in lines if line.strip()) + "\n"


class MarkupAdapter(Adapter):
    name = "markup"

    def supports(self, path: str) -> bool:
        return Path(path).suffix.lower() in MARKUP_EXTENSIONS

    def build_views(self, repo_root: Path, path: str, mirror_dir: Path) -> File:
        source = repo_root / path
        text = source.read_text(encoding="utf-8")
        if not is_minified(text):
            return File(path=path, adapter=self.name, views=[path], baselines={})

        view_abs = mirror_dir / path / f"view{Path(path).suffix.lower()}"
        view_abs.parent.mkdir(parents=True, exist_ok=True)
        view_abs.write_bytes(pretty_print(text).encode("utf-8"))
        view = view_abs.relative_to(repo_root).as_posix()
        return File(path=path, adapter=self.name, views=[view], baselines={})
