"""Register, retarget, and retire checks without reformatting other TOML entries."""

import hashlib
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from .config import ScriptEdge, parse_config, tomllib
from .nodes import fingerprint, split_node


def _validate_files(edge, root):
    if "::" in edge.check:
        raise ValueError("检查脚本必须是文件路径，不能附加片段选择器")
    for spec in (edge.source, edge.target, *edge.watch, edge.check):
        filename, selector = split_node(spec)
        file = root / filename
        if not file.is_file() or not file.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"项目内未找到文件 {filename}")
        if selector:
            fingerprint(file.read_bytes().decode("utf-8"), selector)


def _write(path, text):
    if path.is_symlink():
        raise ValueError("清单不能是符号链接")
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(text.encode("utf-8"))
        if path.exists():
            tmp.chmod(path.stat().st_mode)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _watch(items):
    if items is None:
        return []
    if isinstance(items, (str, bytes, dict)):
        raise ValueError("watch 应为路径或节点列表")
    try:
        return [str(item) for item in items]
    except TypeError as exc:
        raise ValueError("watch 应为路径或节点列表") from exc


def _assignment(key, value):
    return f"{key} = {json.dumps(value, ensure_ascii=False)}"


def _statements(text):
    """Locate complete TOML statements, including multiline arrays and strings."""
    index = -1
    lines = StringIO(text)
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            yield None, None, line
            continue
        while True:
            try:
                item = tomllib.loads(line)
                break
            except ValueError:
                continuation = next(lines, None)
                if continuation is None:
                    raise ValueError("无法定位清单中的关系")
                line += continuation
        if item == {"edges": [{}]}:
            index += 1
        yield index, next(iter(item)), line


def _replacement(statement, new):
    """Keep comments when replacing a field, including comments inside watch arrays."""
    # A '#' inside a string (e.g. ::md=#section) changes the parsed value if
    # text is inserted after it. In a comment the value stays identical.
    start = 0
    comments = []
    parsed = tomllib.loads(statement) if "#" in statement else None
    for match in re.finditer(r"[ \t]*#", statement):
        pos = match.end()
        if pos <= start:
            continue
        if tomllib.loads(statement[:pos] + "x" + statement[pos:]) == parsed:
            start = statement.find("\n", pos)
            if start < 0:
                start = len(statement)
            comments.append(statement[match.start():start].rstrip("\r"))
    newline = "\r\n" if "\r\n" in statement else "\n"
    if not new and not comments:
        return ""
    suffix = newline if statement.endswith("\n") else ""
    return new + newline.join(comments) + suffix


def create(filea, fileb, checkab, *, id=None, config="relations.toml", watch=()):
    """Register two node specs and a project-relative Python script. Return the edge ID."""
    source, target, check = str(filea), str(fileb), str(checkab)
    if id is None:
        key = "\0".join([source, target, check]).encode("utf-8")
        id = Path(check).stem + "-" + hashlib.sha256(key).hexdigest()[:8]
    path = Path(config)
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    if any(line.strip() and not line.lstrip().startswith("#") for line in StringIO(old)):
        if not parse_config(old):
            old = "".join(_replacement(s, "") if key == "edges" else s
                          for _, key, s in _statements(old))
    values = {"id": id, "probe": "python-check", "source": source,
              "target": target, "check": check}
    watched = _watch(watch)
    if watched:
        values["watch"] = watched
    newline = "\r\n" if "\r\n" in old else "\n"
    block = newline.join(_assignment(k, v) for k, v in values.items())
    text = old + (newline if old else "") + "[[edges]]" + newline + block + newline
    edge = parse_config(text)[-1]
    _validate_files(edge, path.parent)
    _write(path, text)
    return id


def _edit(id, path, changes):
    old = path.read_bytes().decode("utf-8")
    edges = parse_config(old)
    index = next((i for i, edge in enumerate(edges) if edge.id == id), None)
    if index is None:
        raise ValueError(f"未找到关系 {id!r}")
    edge = edges[index]
    if changes is not None and not isinstance(edge, ScriptEdge):
        raise ValueError("update 仅支持 python-check 关系")

    result = []
    header = None
    newline = "\r\n" if "\r\n" in old else "\n"
    for i, key, statement in _statements(old):
        if i != index:
            result.append(statement)
            continue
        if header is None:
            header = len(result)
        if changes is None:
            first = len(result) == header
            replacement = "edges = []" if first and len(edges) == 1 else ""
            result.append(_replacement(statement, replacement))
        elif key in changes:
            result.append(_replacement(statement, _assignment(key, changes.pop(key))))
        else:
            result.append(statement)

    if header is None:
        raise ValueError("仅支持修改 [[edges]] 格式的关系")
    if changes is None:
        del edges[index]
    elif changes.keys() == {"watch"}:
        result.insert(header + 1, _assignment("watch", changes["watch"]) + newline)
    elif changes:
        raise ValueError("无法定位要修改的字段")

    text = "".join(result)
    parsed = parse_config(text)
    if changes is not None:
        _validate_files(parsed[index], path.parent)
        edges[index] = parsed[index]
    if parsed != edges:
        raise ValueError("无法安全修改关系，请检查 [[edges]] 格式")
    _write(path, text)
    return id


def update(id, *, source=None, target=None, check=None, watch=None, config="relations.toml"):
    """Update a Python check in place. Omit watch to keep it or pass [] to clear it."""
    changes = {key: str(value) for key, value in
               (("source", source), ("target", target), ("check", check)) if value is not None}
    if watch is not None:
        changes["watch"] = _watch(watch)
    if not changes:
        raise ValueError("请至少指定一项改动")
    return _edit(id, Path(config), changes)


def remove(id, *, config="relations.toml"):
    """Remove exactly one relation, keeping its script and endpoints. Return its ID."""
    return _edit(id, Path(config), None)
