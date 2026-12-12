"""Locate text nodes and follow statically visible Python module dependencies."""

import ast
from collections import defaultdict, deque
import hashlib
from io import StringIO
import keyword
import re
import symtable
from typing import Dict, Tuple


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _selector(selector):
    kind, _, name = selector.partition("=")
    if kind == "py" and all(part.isidentifier() and not keyword.iskeyword(part)
                            for part in name.split(".")):
        return kind, name
    if kind == "const" and name.isidentifier() and not keyword.iskeyword(name):
        return kind, name
    if kind == "md" and name.strip() and name == name.strip() and not re.search(r"[\r\n]", name):
        if not name.startswith("#") or re.fullmatch(r"#[^#\s{}]+", name):
            return kind, name
    raise ValueError(f"无效片段选择器 {selector!r}，请用 md=标题、md=#标识、py=函数名 或 const=常量名")


def split_node(spec: str) -> Tuple[str, str]:
    if not isinstance(spec, str) or "\0" in spec:
        raise ValueError("节点必须是有效的路径字符串")
    path, sep, selector = spec.partition("::")
    if not path.strip():
        raise ValueError("节点缺少文件路径")
    if sep:
        _selector(selector)
    return path, selector


def _unique(matches, name):
    if not matches:
        raise ValueError(f"找不到片段 {name!r}，请检查是否改名、拆分或删除")
    if len(matches) > 1:
        raise ValueError(f"片段 {name!r} 匹配多处，请指定唯一标识")
    return matches[0]


def _headings(lines):
    fence = None
    for i, line in enumerate(lines):
        line = line.rstrip("\r\n")
        if fence:
            if re.fullmatch(r" {0,3}" + fence + fence[0] + r"*[ \t]*", line):
                fence = None
            continue
        opening = re.match(r" {0,3}(`{3,}|~{3,})(.*)", line)
        if opening and (opening[1][0] == "~" or "`" not in opening[2]):
            fence = opening[1]
            continue
        heading = re.fullmatch(r" {0,3}(#{1,6})((?:[ \t].*)?)", line)
        if heading:
            title = re.sub(r"[ \t]+#+[ \t]*$", "", heading[2]).strip()
            marker = re.search(r"(?:^|\s)\{(#[^#\s{}]+)\}$", title)
            if marker:
                title = title[:marker.start()].rstrip()
            yield i, len(heading[1]), title, marker[1] if marker else None


def _section(lines, name):
    headings = list(_headings(lines))
    key = 3 if name.startswith("#") else 2
    start, level, _, _ = _unique([h for h in headings if h[key] == name], name)
    end = next((i for i, depth, _, _ in headings if i > start and depth <= level), len(lines))
    return "".join(lines[start:end])


def _module(text, name):
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError) as exc:
        raise ValueError(f"Python 语法错误，无法定位 {name!r}，{exc}") from exc


def _assignment_name(node):
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
    elif isinstance(node, ast.AnnAssign) and node.value is not None:
        target = node.target
    else:
        return None
    return target.id if isinstance(target, ast.Name) else None


def _definition(scope, kind, name):
    if kind == "const":
        return _unique([n for n in scope.body if _assignment_name(n) == name], name)
    *classes, function = name.split(".")
    for cls in classes:
        scope = _unique([n for n in scope.body if isinstance(n, ast.ClassDef) and n.name == cls], cls)
    return _unique([n for n in scope.body if isinstance(n, _FUNCTIONS) and n.name == function], name)


def _global_reads(node):
    # Ask Python's scope analyzer about this declaration alone. This includes
    # decorators and defaults but excludes shadowing locals and comprehension targets.
    try:
        tables = [symtable.symtable(ast.unparse(node), "<relcheck>", "exec")]
    except SyntaxError as exc:
        raise ValueError(f"Python 作用域分析失败，{exc}") from exc
    reads = set()
    while tables:
        table = tables.pop()
        reads.update(s.get_name() for s in table.get_symbols() if s.is_global() and s.is_referenced())
        tables.extend(table.get_children())
    return reads


def dependencies(text: str, selector: str) -> Dict[str, Tuple[str, ...]]:
    """Map same-module declarations to a shortest reference path from selector."""
    if not selector.startswith(("py=", "const=")):
        return {}
    kind, name = _selector(selector)
    module = _module(text, name)
    root = _definition(module, kind, name)
    return {key: chain for key, chain, _ in _reachable(module, root, name)}


def _declarations(module):
    definitions = defaultdict(list)
    for node in module.body:
        if isinstance(node, _FUNCTIONS):
            definitions[node.name].append(("py", node))
        elif (binding := _assignment_name(node)) is not None:
            definitions[binding].append(("const", node))
    return definitions


def _reachable(module, root, name):
    definitions = _declarations(module)

    seen = set()
    queue = deque([(root, (name,))])
    while queue:
        node, path = queue.popleft()
        for ref in sorted(_global_reads(node) & definitions.keys()):
            kind, target = _unique(definitions[ref], ref)
            key = f"{kind}={ref}"
            if target is root or key in seen:
                continue
            seen.add(key)
            chain = path + (ref,)
            yield key, chain, target
            queue.append((target, chain))


def _python_segment(text, lines, module, node):
    start = node.lineno - 1
    if not isinstance(node, _FUNCTIONS):
        # Do not include an independent second assignment on a shared line.
        if any(other is not node and (other.end_lineno == node.lineno or other.lineno == node.end_lineno)
               for other in module.body):
            return ast.get_source_segment(text, node)
    elif node.decorator_list:
        # A parenthesized decorator expression may start below the '@(' line.
        start = node.decorator_list[0].lineno - 1
        while start > 0 and not lines[start].lstrip().startswith("@"):
            start -= 1
    return "".join(lines[start:node.end_lineno])


def extract(text: str, selector: str) -> str:
    """Preserve the exact lines, including headings, indentation, and newlines."""
    if not selector:
        return text
    kind, name = _selector(selector)
    lines = StringIO(text, newline="").readlines()
    if kind == "md":
        return _section(lines, name)
    module = _module(text, name)
    return _python_segment(text, lines, module, _definition(module, kind, name))


def fingerprint(text, selector, *, infer_dependencies=True):
    """Keep the selected text separate from its trigger-only dependencies."""
    def digest(fragment):
        return hashlib.sha256(fragment.encode("utf-8")).hexdigest()

    if not infer_dependencies or not selector.startswith(("py=", "const=")):
        fragment = extract(text, selector)
        return fragment, digest(fragment), {}

    # Parse the module once even when a function references many declarations.
    kind, name = _selector(selector)
    module = _module(text, name)
    node = _definition(module, kind, name)
    lines = StringIO(text, newline="").readlines()
    fragment = _python_segment(text, lines, module, node)
    links = {}
    for key, chain, target in _reachable(module, node, name):
        part = _python_segment(text, lines, module, target)
        links[key] = {"path": list(chain), "sha256": digest(part)}
    return fragment, digest(fragment), links
