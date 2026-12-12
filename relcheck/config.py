"""Read and validate relations.toml before executing any project code."""

from dataclasses import dataclass, fields
from pathlib import PurePosixPath, PureWindowsPath
from typing import List, Tuple, Union

from .nodes import split_node

try:
    import tomllib
except ImportError:  # Python 3.9/3.10
    try:
        import tomli as tomllib
    except ImportError:
        # Allows an offline checkout on macOS with the bundled Python and pip.
        from pip._vendor import tomli as tomllib


@dataclass(frozen=True)
class Check:
    argv: Tuple[str, ...]
    artifact: str
    field: str
    marker_count: int


@dataclass(frozen=True)
class Edge:
    id: str
    probe: str
    source: str
    anchor: str
    replacement: str
    wheel_member: str
    watch: Tuple[str, ...]
    project: str
    checks: Tuple[Check, ...]


@dataclass(frozen=True)
class ScriptEdge:
    id: str
    probe: str
    source: str
    target: str
    check: str
    watch: Tuple[str, ...] = ()


def _table(data, cls, where):
    if not isinstance(data, dict):
        raise ValueError(f"{where} 必须是表")
    unknown = data.keys() - {f.name for f in fields(cls)}
    if unknown:
        raise ValueError(f"{where} 未知配置项 {', '.join(sorted(unknown))}")


def _string(value, where):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"{where} 必须是非空字符串")
    return value


def _path(value, where, allow_dot=False):
    path = PurePosixPath(_string(value, where))
    if (path.is_absolute() or PureWindowsPath(str(path)).drive or ".." in path.parts or "\\" in value
            or (not allow_dot and not path.parts)):
        raise ValueError(f"{where} 必须是目录内的相对路径，收到 {value!r}")
    return str(path)


def _check(data, where):
    _table(data, Check, where)
    argv = data.get("argv")
    if (not isinstance(argv, list) or len(argv) < 3
            or argv[:2] != ["{python}", "-m"]
            or not all(isinstance(arg, str) and "\0" not in arg for arg in argv)
            or not all(part.isidentifier() for part in argv[2].split("."))):
        raise ValueError(f"{where}.argv 需为 ['{{python}}', '-m', '模块名', ...]")
    if data.get("field") != "html_title":
        raise ValueError(f"{where}.field 仅支持 html_title")
    count = data.get("marker_count")
    if type(count) is not int or count < 0:
        raise ValueError(f"{where}.marker_count 必须为非负整数")
    return Check(tuple(argv), _path(data.get("artifact"), f"{where}.artifact"),
                 data["field"], count)


def _node(value, where):
    path, selector = split_node(_string(value, where))
    path = _path(path, where)
    return f"{path}::{selector}" if selector else path


def parse_config(text: str) -> List[Union[Edge, ScriptEdge]]:
    try:
        doc = tomllib.loads(text)
    except ValueError as exc:
        raise ValueError(f"TOML 语法错误，{exc}") from exc
    if set(doc) != {"edges"} or not isinstance(doc["edges"], list):
        raise ValueError("清单顶层应只包含 [[edges]] 关系列表")

    edges = []
    seen = set()
    for i, raw in enumerate(doc["edges"], 1):
        where = f"edges[{i}]"
        script = isinstance(raw, dict) and raw.get("probe") == "python-check"
        _table(raw, ScriptEdge if script else Edge, where)
        name = _string(raw.get("id"), f"{where}.id")
        if name in seen:
            raise ValueError(f"重复关系 id {name!r}")
        seen.add(name)
        items = raw.get("watch", [])
        if not isinstance(items, list):
            raise ValueError(f"{name}.watch 必须是路径列表")
        locator = _node if script else _path
        watch = tuple(locator(item, f"{name}.watch") for item in items)
        if script:
            check = _path(raw.get("check"), f"{name}.check")
            if not check.endswith(".py"):
                raise ValueError(f"{name}.check 必须指向 Python 脚本")
            edges.append(ScriptEdge(name, raw["probe"], _node(raw.get("source"), f"{name}.source"),
                                    _node(raw.get("target"), f"{name}.target"), check, watch))
            continue
        if raw.get("probe") != "installed-text-marker":
            raise ValueError(f"{name}.probe 仅支持 installed-text-marker 或 python-check")
        project = _path(raw.get("project", "."), f"{name}.project", allow_dot=True)
        source = _path(raw.get("source"), f"{name}.source")
        if PurePosixPath(project) not in PurePosixPath(source).parents:
            raise ValueError(f"{name}.source 必须在 project 目录中")
        replacement = _string(raw.get("replacement"), f"{name}.replacement")
        if replacement.count("{marker}") != 1:
            raise ValueError(f"{name}.replacement 必须恰好包含一个 {{marker}}")
        checks = raw.get("checks")
        if not isinstance(checks, list) or not checks:
            raise ValueError(f"{name} 至少需要一个 [[edges.checks]]")
        edges.append(Edge(
            id=name, probe=raw["probe"], project=project, source=source,
            anchor=_string(raw.get("anchor"), f"{name}.anchor"),
            replacement=replacement,
            wheel_member=_path(raw.get("wheel_member"), f"{name}.wheel_member"),
            watch=watch,
            checks=tuple(_check(c, f"{name}.checks[{j}]")
                         for j, c in enumerate(checks, 1)),
        ))
    return edges
