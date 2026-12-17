"""One relation namespace over the original project files. Never mirror or migrate edges."""
from __future__ import annotations

from pathlib import Path
import sys

from . import git, registration
from .config import parse_config
from .engine import Engine
from .model import CheckType, Kind
from .store import Store


def staged_source(root, name):
    """Check both revisions. An unstaged deletion must not disable a hook."""
    return bool(git._run(root, ["ls-files", "--cached", "--", name])
                or (git.has_head(root) and git._run(root, ["ls-tree", "HEAD", "--", name])))


def sources(config, staged=False):
    config = Path(config)
    root = config.parent.resolve()
    manifest = config.is_file()
    graph = config.name == "relations.toml" and Store(root).graph_path.is_file()
    if staged and config.name == "relations.toml":
        manifest = manifest or staged_source(root, config.name)
        graph = graph or staged_source(root, ".relcheck/graph.json")
    return manifest, graph


def engine(root):
    if sys.version_info < (3, 10):
        raise ValueError("图关系需要 Python 3.10+")
    if git.repo_root(root).resolve() != root.resolve():
        raise ValueError("图关系需要在 Git 根目录操作")
    return Engine(root)


def location(section, *, symbols=False):
    if not section:
        return "?"
    first, last = section.lines
    symbol = "::" + section.symbol.split("::")[-1] if symbols and section.symbol else ""
    return f"{section.file}{symbol}:{first}-{last}"


def list_relations(*, config="relations.toml", symbols=False):
    path = Path(config)
    manifest, graph = sources(path)
    rows = []
    if manifest:
        for edge in parse_config(path.read_text(encoding="utf-8")):
            rows.append(dict(id="toml:" + edge.id, source=edge.source,
                             target=getattr(edge, "target", None) or edge.wheel_member,
                             type=edge.probe, check=getattr(edge, "check", None),
                             watch=list(edge.watch)))
    if graph:
        g = Store(path.parent).load_graph()
        for e in g.edges:
            rows.append(dict(id="graph:" + e.id, source=location(g.section(e.from_), symbols=symbols),
                             target=location(g.section(e.to), symbols=symbols), type=e.check.type.value,
                             watch=[location(g.section(sid), symbols=symbols) for sid in e.watch],
                             check=e.check.spec, state=e.state.value, blocking=e.check.blocking))
    return rows


def resolve(name, config):
    """A bare ID must identify exactly one relation."""
    if name.startswith(("toml:", "graph:")):
        if name.startswith("graph:") and Path(config).name != "relations.toml":
            raise ValueError("自定义清单不能访问图关系")
        return name.split(":", 1)
    hits = [row["id"].split(":", 1) for row in list_relations(config=config)
            if row["id"].split(":", 1)[1] == name]
    if not hits:
        raise ValueError(f"未找到关系 {name!r}")
    if len(hits) != 1:
        raise ValueError(f"关系 {name!r} 重名，请指定 toml:{name} 或 graph:{name}")
    return hits[0]


def create(filea, fileb, checkab, *, id=None, config="relations.toml", watch=(),
           check_type="python-check", kind="contract"):
    """Register a Python probe by default, or a native graph check when explicitly selected."""
    if check_type == "python-check":
        if isinstance(id, str) and id.startswith(("graph:", "toml:")):
            raise ValueError("关系 ID 不能以 graph: 或 toml: 开头")
        if kind != "contract":
            raise ValueError("--kind 仅用于图关系")
        return registration.create(filea, fileb, checkab, id=id, config=config, watch=watch)
    if id is not None or Path(config).name != "relations.toml":
        raise ValueError("图关系自动分配 ID，不接受自定义清单名")
    spec = str(checkab)
    if not spec.strip():
        raise ValueError("检查内容不能为空")
    eng = engine(Path(config).parent)
    edge = eng.link(str(filea), str(fileb), Kind(kind).value, CheckType(check_type).value, spec,
                    pending=True, watch=watch)
    return "graph:" + edge.id


def update(id, *, source=None, target=None, check=None, watch=None, config="relations.toml"):
    backend, key = resolve(id, config)
    if backend == "graph":
        engine(Path(config).parent).relink(key, source, target, spec=check, watch=watch)
        return "graph:" + key
    return registration.update(key, source=source, target=target, check=check, watch=watch, config=config)


def delete(id, *, config="relations.toml"):
    backend, key = resolve(id, config)
    if backend == "graph":
        engine(Path(config).parent).unlink(key)
        return "graph:" + key
    return registration.remove(key, config=config)
