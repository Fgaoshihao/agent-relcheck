"""Binary adapter: the whole file is one section; any byte change fires its edges."""
from __future__ import annotations

from pathlib import Path

from relcheck.adapters.base import Adapter
from relcheck.model import File

BINARY_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".tif", ".tiff",
    ".zip", ".gz", ".tar", ".7z", ".rar", ".jar", ".whl",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".o", ".a", ".class", ".pyc",
    ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".wav", ".mp4", ".mov", ".avi",
    ".sqlite", ".db", ".pkl", ".npy",
})


class BinaryAdapter(Adapter):
    name = "binary"

    def supports(self, path: str) -> bool:
        return Path(path).suffix.lower() in BINARY_EXTENSIONS

    def build_views(self, repo_root: Path, path: str, mirror_dir: Path) -> File:
        # The file is its own single view; no mirror copy.
        return File(path=path, adapter=self.name, views=[path], baselines={})
