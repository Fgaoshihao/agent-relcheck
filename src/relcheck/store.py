"""Read/write `.relcheck/graph.json`, `index.json` and `config.json` (WP1).

All files live under `<root>/.relcheck/`. Writes are atomic (temp file + replace) and
JSON is pretty-printed with stable key order so diffs stay small. Missing files load
as empty defaults.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Union

from . import model
from .model import Config, Graph, Index

DIR_NAME = ".relcheck"


class StoreError(Exception):
    """A store file is unreadable or malformed."""


class Store:
    def __init__(self, root: Union[str, Path]):
        self.root = Path(root)
        self.dir = self.root / DIR_NAME
        self.graph_path = self.dir / "graph.json"
        self.index_path = self.dir / "index.json"
        self.config_path = self.dir / "config.json"

    # -- layout -------------------------------------------------------------
    def exists(self) -> bool:
        return self.dir.is_dir()

    def init(self) -> None:
        """Create `.relcheck/` (and its checks/ and mirror/ dirs); keeps existing files."""
        for sub in ("", "checks", "mirror", "reports"):
            (self.dir / sub).mkdir(parents=True, exist_ok=True)

    # -- graph / index / config ---------------------------------------------
    def load_graph(self) -> Graph:
        return self._load(self.graph_path, model.graph_from_dict, Graph)

    def save_graph(self, graph: Graph) -> None:
        self._write(self.graph_path, model.graph_to_dict(graph))

    def load_index(self) -> Index:
        return self._load(self.index_path, model.index_from_dict, Index)

    def save_index(self, index: Index) -> None:
        self._write(self.index_path, model.index_to_dict(index))

    def load_config(self) -> Config:
        return self._load(self.config_path, model.config_from_dict, Config)

    def save_config(self, config: Config) -> None:
        self._write(self.config_path, model.config_to_dict(config))

    # -- helpers ------------------------------------------------------------
    def _load(self, path: Path, parse, default):
        if not path.exists():
            return default()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return parse(data)
        except (ValueError, KeyError, TypeError, IndexError) as e:
            raise StoreError(f"cannot read {path}: {e}") from e

    def _write(self, path: Path, data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
