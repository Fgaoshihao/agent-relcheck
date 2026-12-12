"""Register a checked-in Python script as a relationship check."""

import hashlib
import json
from pathlib import Path

from .config import parse_config
from .nodes import fingerprint, split_node


def create(filea, fileb, checkab, *, id=None, config="relations.toml", watch=()):
    """Register two node specs and a project-relative Python script. Return the edge ID."""
    source, target, check = str(filea), str(fileb), str(checkab)
    if id is None:
        key = "\0".join([source, target, check]).encode("utf-8")
        id = Path(check).stem + "-" + hashlib.sha256(key).hexdigest()[:8]
    path = Path(config)
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if old.strip().replace(" ", "") == "edges=[]":
        old = ""
    values = {"id": id, "probe": "python-check", "source": source,
              "target": target, "check": check}
    if isinstance(watch, (str, bytes)):
        raise ValueError("watch 应为路径或节点列表")
    if watch:
        values["watch"] = [str(item) for item in watch]
    block = "\n".join(f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in values.items())
    text = old + ("\n" if old else "") + "[[edges]]\n" + block + "\n"
    edge = parse_config(text)[-1]
    for spec in (edge.source, edge.target, *edge.watch, edge.check):
        filename, selector = split_node(spec)
        file = path.parent / filename
        if not file.is_file() or not file.resolve().is_relative_to(path.parent.resolve()):
            raise ValueError(f"项目内未找到文件 {filename}")
        if selector:
            fingerprint(file.read_bytes().decode("utf-8"), selector)
    path.write_text(text, encoding="utf-8")
    return id
