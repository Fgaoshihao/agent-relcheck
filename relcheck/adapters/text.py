"""Text adapter: plain text and source files are diffed in place, with no mirror copy."""
from __future__ import annotations

from pathlib import Path

from relcheck.adapters.base import Adapter
from relcheck.model import File

TEXT_EXTENSIONS = frozenset({
    ".py", ".md", ".txt", ".rst", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".csv", ".tsv", ".env", ".sh", ".bat", ".ps1", ".js", ".jsx", ".ts", ".tsx",
    ".java", ".c", ".h", ".cpp", ".hpp", ".go", ".proto", ".rs", ".rb", ".sql", ".tex", ".bib",
    ".gitignore", ".editorconfig",
})


class TextAdapter(Adapter):
    name = "text"

    def supports(self, path: str) -> bool:
        p = Path(path)
        return p.suffix.lower() in TEXT_EXTENSIONS or p.name in TEXT_EXTENSIONS

    def build_views(self, repo_root: Path, path: str, mirror_dir: Path) -> File:
        # Read in place: the view is the file itself, so no copy is made.
        return File(path=path, adapter=self.name, views=[path], baselines={})
