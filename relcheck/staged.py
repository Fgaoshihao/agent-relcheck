"""Select edges using HEAD and the Git index. Never read worktree project files."""

from dataclasses import dataclass, field, fields
from pathlib import Path, PurePosixPath
import subprocess

from .config import ScriptEdge, parse_config
from .imports import DependencyIndex
from .nodes import fingerprint, split_node


@dataclass
class Selection:
    root: Path
    edges: list = field(default_factory=list)
    reasons: dict = field(default_factory=dict)
    changes: list = field(default_factory=list)
    reviews: dict = field(default_factory=dict)
    unmapped: list = field(default_factory=list)
    skipped: dict = field(default_factory=dict)


def _git(root, *args, optional=False):
    result = subprocess.run(["git", *args], cwd=root, capture_output=True)
    if result.returncode:
        if optional:
            return None
        raise ValueError(f"Git {args[0]} 失败，{result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def _files(edge):
    if isinstance(edge, ScriptEdge):
        return {edge.check}
    project = PurePosixPath(edge.project)
    return {edge.source, *edge.watch, str(project / "pyproject.toml"), str(project / "setup.cfg")}


def _review(old, new):
    if old.probe != new.probe:
        return "替换了关系验证器"
    removed = set(old.watch) - set(new.watch)
    if removed:
        return "移除显式依赖 " + "、".join(sorted(removed))
    if isinstance(old, ScriptEdge):
        if old.check != new.check:
            return f"检查脚本从 {old.check} 改为 {new.check}"
        return None
    for item in old.checks:
        if item in new.checks:
            continue
        for other in new.checks:
            if (item.argv, item.artifact, item.field) == (other.argv, other.artifact, other.field):
                return f"marker_count 从 {item.marker_count} 改为 {other.marker_count}"
        return f"原有验收场景被移除或替换 {' '.join(item.argv)}"
    return None


def _node_change(before, after, spec, changed, known, infer_dependencies):
    """Compare the owning node and its complete dependency set across revisions."""
    path, selector = split_node(spec)
    direct = path in changed
    follow = infer_dependencies and selector.startswith(("py=", "const="))
    if not direct and not (follow and any(p.endswith(".py") for p in changed)):
        return None, False
    if not selector:
        return f"文件改动 {path}", True
    try:
        if direct:
            old, new = before.read(path), after.read(path)
            if old is None or new is None:
                return f"文件新增或删除 {path}", True
            _, left, _ = fingerprint(old, selector, infer_dependencies=False)
            _, right, _ = fingerprint(new, selector, infer_dependencies=False)
            if left != right:
                return f"片段改动 {spec}（{left[:8]} → {right[:8]}）", True
        if not follow:
            return None, direct
        old_links = before.links(spec, include_local=True)
        new_links = after.links(spec, include_local=True)
    except (ValueError, OSError, RecursionError) as exc:
        return f"片段或依赖需重新定位 {spec}（{exc}）", True

    keys = old_links.keys() | new_links.keys()
    paths = {split_node(key)[0] for key in keys}
    known.update(paths)
    reasons = []
    for key in sorted(keys):
        previous, current = old_links.get(key), new_links.get(key)
        if previous == current:
            continue
        chain = " → ".join((current or previous)["path"])
        action = "新增" if not previous else "移除" if not current else "改动"
        reasons.append(f"依赖{action} {key}（{chain}）")
    return "、".join(reasons) or None, direct or bool(paths & changed)


def prepare(root: Path, dest: Path, *, infer_dependencies=True, allow_empty=False) -> Selection:
    prefix = _git(root, "rev-parse", "--show-prefix", optional=True)
    if prefix is None:
        raise ValueError("--staged 需要 Git 工作区。检查当前目录请使用 relcheck verify")
    prefix = prefix.decode().rstrip("\n")
    changed = set(_git(root, "diff", "--cached", "--no-renames", "--name-only",
                       "--relative", "-z", "--", ".").decode().split("\0")) - {""}
    blobs = {}
    for entry in _git(root, "ls-files", "--stage", "-z", "--", ".").split(b"\0"):
        if not entry:
            continue
        if not entry.startswith((b"100644 ", b"100755 ")):
            raise ValueError(f"暂存快照不支持符号链接或子模块，{entry.decode(errors='replace')}")
        meta, name = entry.split(b"\t", 1)
        blobs[name] = meta.split()[1].decode("ascii")
    _git(root, "checkout-index", "--all", "--prefix=" + str(dest.resolve()) + "/")
    snapshot = dest / prefix
    selection = Selection(snapshot)
    manifest = "relations.toml"
    old = {}
    if (_git(root, "rev-parse", "--verify", "HEAD", optional=True)
            and _git(root, "ls-tree", "HEAD", "--", manifest)):
        text = _git(root, "show", f"HEAD:{prefix}{manifest}").decode()
        old = {e.id: e for e in parse_config(text)}
    current = snapshot / manifest
    new = {}
    if current.is_file():
        text = current.read_text(encoding="utf-8")
        if any(line.strip() and not line.lstrip().startswith("#") for line in text.splitlines()):
            new = {e.id: e for e in parse_config(text)}
    if not new and not old and not (allow_empty and current.is_file() and parse_config(text) == []):
        raise ValueError("暂存区缺少有效的 relations.toml 关系，请先 git add")

    def from_head(path):
        data = _git(root, "show", f"HEAD:{prefix}{path}", optional=True)
        return data.decode("utf-8") if data is not None else None

    before = DependencyIndex(root, read=from_head)

    def from_index(path):
        # Fingerprint Git blobs on both sides. checkout-index can expand LF to CRLF.
        oid = blobs.get(path.encode("utf-8"))
        if oid is None:
            return None
        if path not in changed:
            return before.read(path)
        return _git(root, "cat-file", "blob", oid).decode("utf-8")

    after = DependencyIndex(snapshot, read=from_index)
    reasons = {name: [] for name in new}
    known = {manifest}
    for name in old:
        if name not in new:
            selection.changes.append(f"删除关系 {name}")
            selection.reviews[name] = "已删除必验关系"
    for name, edge in new.items():
        previous = old.get(name)
        if previous is None:
            selection.changes.append(f"新增关系 {name}")
            reasons[name].append("新增关系")
        elif previous != edge:
            keys = [f.name for f in fields(edge) if getattr(previous, f.name, None) != getattr(edge, f.name)]
            selection.changes.append(f"修改关系 {name}（{', '.join(keys)}）")
            reasons[name].append("关系定义改动")
            review = _review(previous, edge)
            if review:
                selection.reviews[name] = review

    # Map both versions so a rename/deletion is attributed to the old relationship too.
    for edge in dict.fromkeys([*old.values(), *new.values()]):
        files = _files(edge)
        known.update(files)
        if edge.id in new:
            reasons[edge.id].extend(f"文件改动 {path}" for path in sorted(files & changed))
        if not isinstance(edge, ScriptEdge):
            continue
        if edge.check in changed:
            selection.changes.append(f"检查脚本改动 {edge.check}（{edge.id}）")
        for spec in dict.fromkeys((edge.source, edge.target, *edge.watch)):
            path, _ = split_node(spec)
            known.add(path)
            if edge.id not in new or edge.id not in old:
                continue
            reason, inspected = _node_change(before, after, spec, changed, known, infer_dependencies)
            if reason:
                reasons[edge.id].append(("显式监视 " if spec in edge.watch else "") + reason)
            elif inspected:
                selection.skipped.setdefault(edge.id, []).append(f"{spec} 及已跟踪依赖未变")

    core = sorted(path for path in changed if path.startswith("relcheck/") and path.endswith(".py"))
    if core:
        selection.changes.append("共用验证器改动 " + "、".join(core))
    selection.unmapped = sorted(changed - known - set(core))
    for name, edge in new.items():
        if core:
            reasons[name].append("共用验证器改动")
        if selection.unmapped:
            reasons[name].append("存在未映射改动，回退全量")
        if reasons[name]:
            selection.skipped.pop(name, None)
            selection.edges.append(edge)
            selection.reasons[name] = list(dict.fromkeys(reasons[name]))
    return selection
