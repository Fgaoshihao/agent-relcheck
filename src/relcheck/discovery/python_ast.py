"""Python discovery (WP9a): explicit edges from the AST.

* call edges: a function (or module-level statement) that calls a function defined in
  another tracked file (or elsewhere in its own file) -> that function. Kind `contract`,
  static check "signature". `from` is the caller, `to` the callee (WP5 convention).
* path edges: a string literal equal to a tracked file path -> that file. Kind `resource`,
  static check "exists".
"""
from __future__ import annotations

import ast
from pathlib import Path, PurePosixPath

from relcheck.discovery.base import Collector, Discoverer, read_lines
from relcheck.model import Check, CheckType, Edge, File, Graph, Kind, Nature, Section, Source

SIGNATURE = Check(CheckType.STATIC, "signature")
EXISTS = Check(CheckType.STATIC, "exists")


def _module_names(path: str) -> list[str]:
    """Dotted names a file may be imported as: every suffix of its path ('src/a/b.py' ->
    'src.a.b', 'a.b', 'b')."""
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return [".".join(parts[i:]) for i in range(len(parts))]


class PythonAstDiscoverer(Discoverer):
    def discover(self, repo_root, files, graph):
        c = Collector(graph)
        py = {f.path: f for f in files if f.path.endswith(".py")}
        trees: dict[str, ast.Module] = {}
        for path, f in py.items():
            src = "\n".join(read_lines(repo_root, f.views[0] if f.views else path))
            try:
                trees[path] = ast.parse(src)
            except SyntaxError:
                continue
        by_mod: dict[str, str] = {}
        for p in sorted(trees):
            for m in _module_names(p):
                by_mod.setdefault(m, p)
        defs = {p: self._top_functions(t) for p, t in trees.items()}
        tracked = {f.path: f for f in files}

        for path, tree in trees.items():
            names, mods = self._imports(tree, path, by_mod)
            for owner, nodes in self._owners(tree):
                for node in nodes:
                    for call in (n for n in ast.walk(node) if isinstance(n, ast.Call)):
                        target = self._resolve(call.func, path, names, mods, defs)
                        if target is None:
                            continue
                        tfile, fn = target
                        callee = c.section(tfile, (fn.lineno, fn.end_lineno), f"{self._mod(tfile)}::{fn.name}")
                        caller = owner(c, path)
                        c.edge(caller, callee, Kind.CONTRACT, Nature.EXPLICIT, Source.AST, SIGNATURE)
                    for s in (n for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)):
                        tf = tracked.get(s.value.replace("\\", "/").lstrip("./")) if s.value else None
                        if tf is None or tf.path == path or not tf.views:
                            continue
                        n_lines = max(1, len(read_lines(repo_root, tf.views[0])))
                        target_sec = c.section(tf.views[0], (1, n_lines if tf.adapter != "binary" else 1))
                        c.edge(owner(c, path), target_sec, Kind.RESOURCE, Nature.EXPLICIT, Source.AST,
                               Check(CheckType.STATIC, f"exists:{tf.path}"))
        return c.sections, c.edges

    @staticmethod
    def _mod(path: str) -> str:
        return PurePosixPath(path).stem

    @staticmethod
    def _top_functions(tree: ast.Module) -> dict[str, ast.AST]:
        return {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

    def _owners(self, tree: ast.Module):
        """Yield (section factory, nodes) per top-level function / statement."""
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield (lambda c, p, n=node: c.section(p, (n.lineno, n.end_lineno), f"{self._mod(p)}::{n.name}")), [node]
            elif isinstance(node, ast.ClassDef):
                for m in node.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        yield (lambda c, p, m=m, k=node: c.section(
                            p, (m.lineno, m.end_lineno), f"{self._mod(p)}::{k.name}.{m.name}")), [m]
            elif not isinstance(node, (ast.Import, ast.ImportFrom)):
                yield (lambda c, p, n=node: c.section(p, (n.lineno, n.end_lineno))), [node]

    @staticmethod
    def _imports(tree, path, by_mod):
        """names: local name -> (file, original name); mods: local alias -> file."""
        names: dict[str, tuple[str, str]] = {}
        mods: dict[str, str] = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module and not n.level:
                src = by_mod.get(n.module)
                for a in n.names:
                    sub = by_mod.get(f"{n.module}.{a.name}")
                    if sub:
                        mods[a.asname or a.name] = sub
                    elif src:
                        names[a.asname or a.name] = (src, a.name)
            elif isinstance(n, ast.ImportFrom) and n.level:
                base = PurePosixPath(path).parent
                for _ in range(n.level - 1):
                    base = base.parent
                dotted = ".".join([*base.parts, *(n.module.split(".") if n.module else [])])
                for a in n.names:
                    sub = by_mod.get(f"{dotted}.{a.name}".strip("."))
                    src = by_mod.get(dotted) if dotted else None
                    if sub:
                        mods[a.asname or a.name] = sub
                    elif src:
                        names[a.asname or a.name] = (src, a.name)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    f = by_mod.get(a.name)
                    if f:
                        mods[a.asname or a.name] = f
        return names, mods

    @staticmethod
    def _resolve(func, path, names, mods, defs):
        if isinstance(func, ast.Name):
            if func.id in names:
                f, orig = names[func.id]
                fn = defs.get(f, {}).get(orig)
                return (f, fn) if fn else None
            fn = defs.get(path, {}).get(func.id)
            return (path, fn) if fn else None
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            f = mods.get(func.value.id)
            fn = defs.get(f, {}).get(func.attr) if f else None
            return (f, fn) if fn else None
        return None
