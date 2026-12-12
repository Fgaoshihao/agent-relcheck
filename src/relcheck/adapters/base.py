"""Adapter interface: turn a tracked file into diffable view file(s). WP3, WP4 implement it."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from relcheck.model import File


class Adapter(ABC):
    name: str  # "text" | "markup" | "office" | "pdf" | "binary"

    @abstractmethod
    def supports(self, path: str) -> bool:
        """True if this adapter handles the repo-relative `path` (by extension)."""

    @abstractmethod
    def build_views(self, repo_root: Path, path: str, mirror_dir: Path) -> File:
        """Return a File whose `views` are repo-relative view paths, UTF-8, LF line endings.

        Text: the file itself, no copy. Others: write normalised views under `mirror_dir`
        (`.relcheck/mirror/<path>/...`). Binary: views == [path], treated as one section.
        """
