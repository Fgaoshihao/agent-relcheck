"""Resolve statically named local imports without importing any project code."""

import ast
from collections import defaultdict, deque
from dataclasses import dataclass
from functools import cache
import hashlib
from io import StringIO
from pathlib import Path, PurePosixPath

from .nodes import (_declarations, _definition, _global_reads, _module,
                    _python_segment, split_node)


@dataclass(frozen=True)
class _Import:
    module: str
    level: int = 0
    member: str = ""
    prefix: tuple = ()


def _imports(module):
    bindings = defaultdict(set)
    for node in module.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                head, *tail = alias.name.split(".")
                # "import a.b" binds a, whereas "import a.b as c" binds c.
                prefix = () if alias.asname else tuple(tail)
                bindings[alias.asname or head].add(_Import(alias.name, prefix=prefix))
        elif isinstance(node, ast.ImportFrom) and node.module != "__future__":
            for alias in node.names:
                if alias.name != "*":
                    bindings[alias.asname or alias.name].add(
                        _Import(node.module or "", node.level, alias.name))
    return bindings


class _Source:
    def __init__(self, path, text):
        self.text = text
        self.lines = StringIO(text, newline="").readlines()
        self.tree = _module(text, str(path))
        self.declarations = _declarations(self.tree)
        self.imports = _imports(self.tree)

    def references(self, node):
        names = _global_reads(node)
        refs = {(name, ()) for name in names if name in self.declarations or name in self.imports}
        if names.intersection(self.imports):
            for item in ast.walk(node):
                if not isinstance(item, ast.Attribute) or not isinstance(item.ctx, ast.Load):
                    continue
                attrs = []
                while isinstance(item, ast.Attribute):
                    attrs.append(item.attr)
                    item = item.value
                if isinstance(item, ast.Name) and item.id in names and item.id in self.imports:
                    refs.add((item.id, tuple(reversed(attrs))))
        return sorted(refs)

    def digest(self, node):
        part = _python_segment(self.text, self.lines, self.tree, node)
        return hashlib.sha256(part.encode("utf-8")).hexdigest()


def _reader(root):
    root = root.resolve()

    def read(name):
        path = root / name
        if not path.is_file():
            return None
        if path.resolve() != path:
            raise ValueError(f"依赖路径包含符号链接 {name}")
        return path.read_bytes().decode("utf-8")

    return read


class _Snapshot:
    """Caches are private to one snapshot. Even a missing HEAD file stays missing."""

    def __init__(self, read):
        self.read = cache(read)
        self.sources = {}

    def source(self, path):
        if path not in self.sources:
            text = self.read(str(path))
            if text is None:
                raise ValueError(f"找不到 Python 文件 {path}")
            self.sources[path] = _Source(path, text)
        return self.sources[path]

    def locate(self, path, module, level):
        if level:
            if level > len(path.parent.parts):
                return None
            bases = {path.parents[level - 1]}
        else:
            bases = {PurePosixPath("."), PurePosixPath("src")}
            bases.update(p for p in path.parents if p.name == "src")
            if path.parent not in bases and self.read(str(path.parent / "__init__.py")) is None:
                bases.add(path.parent)
        found = set()
        for base in sorted(bases):
            stem = base.joinpath(*module.split("."))
            candidates = [stem / "__init__.py"]
            if module:
                candidates.append(stem.with_suffix(".py"))
            for candidate in candidates:
                if self.read(str(candidate)) is not None:
                    found.add(candidate)
        if len(found) > 1:
            raise ValueError(f"{path} 导入 {module} 匹配多处，{'、'.join(map(str, sorted(found)))}")
        return next(iter(found), None)

    def resolve(self, path, name, attrs, visited=frozenset()):
        """Follow aliases and re-exports until reaching a single declaration."""
        if (path, name) in visited:
            return None
        source = self.source(path)
        local = source.declarations.get(name, ())
        bindings = [b for b in source.imports.get(name, ())
                    if attrs[:len(b.prefix)] == b.prefix]
        if len(local) + len(bindings) > 1:
            raise ValueError(f"{path} 中 {name} 有多个绑定，无法确定依赖")
        if local:
            kind, node = local[0]
            return path, f"{kind}={name}", node
        if not bindings:
            return None

        binding = bindings[0]
        attrs = attrs[len(binding.prefix):]
        if not binding.member and not attrs:
            return None
        visited = visited | {(path, name)}
        target = self.locate(path, binding.module, binding.level)
        if binding.member:
            if target:
                declaration = self.resolve(target, binding.member, attrs, visited)
                if declaration or target.name != "__init__.py":
                    return declaration
            # "from pkg import settings" may refer to pkg/settings.py.
            if not attrs:
                return None
            submodule = ".".join(filter(None, (binding.module, binding.member)))
            target = self.locate(path, submodule, binding.level)
        if target:
            return self.resolve(target, attrs[0], attrs[1:], visited)
        return None


def _label(path, name):
    parts = list(path.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    if "src" in parts:
        parts = parts[parts.index("src") + 1:]
    return ".".join([*parts, name])


class DependencyIndex(_Snapshot):
    """Resolve a batch of node specs against one immutable project snapshot."""

    def __init__(self, root: Path, *, read=None):
        super().__init__(_reader(root) if read is None else read)
        self.targets = {}

    def links(self, spec: str, *, include_local=False) -> dict:
        return _links(self, spec, include_local=include_local)


def cross_links(root: Path, spec: str, *, read=None) -> dict:
    return DependencyIndex(root, read=read).links(spec)


def _links(snapshot, spec, *, include_local):
    filename, selector = split_node(spec)
    if not selector.startswith(("py=", "const=")):
        return {}
    owner = PurePosixPath(filename)
    if owner.is_absolute() or ".." in owner.parts or "\\" in filename:
        raise ValueError(f"依赖分析需要项目内相对路径 {filename}")
    kind, name = selector.split("=", 1)
    source = snapshot.source(owner)
    start = _definition(source.tree, kind, name)
    if not source.imports and not include_local:
        return {}

    links = {}
    seen = {(owner, selector)}
    queue = deque([(owner, start, [name], False)])
    while queue:
        path, node, chain, crossed = queue.popleft()
        if node not in snapshot.targets:
            snapshot.targets[node] = [
                snapshot.resolve(path, ref, attrs)
                for ref, attrs in snapshot.source(path).references(node)
            ]
        for resolved in snapshot.targets[node]:
            if not resolved:
                continue
            target, key, declaration = resolved
            if (target, key) in seen:
                continue
            seen.add((target, key))
            name = key.split("=", 1)[1]
            route = chain + [name if target == owner else _label(target, name)]
            external = crossed or target != owner
            if external or include_local:
                links[f"{target}::{key}"] = {
                    "path": route, "sha256": snapshot.source(target).digest(declaration)}
            queue.append((target, declaration, route, external))
    return links
