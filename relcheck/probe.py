"""Run an installed marker probe or a registered script in disposable copies."""

import hashlib
import json
from html.parser import HTMLParser
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import uuid
from zipfile import BadZipFile, ZipFile

from .config import ScriptEdge
from .imports import DependencyIndex
from .nodes import fingerprint, split_node


VARIANTS = {"baseline": "原版", "modified": "改动版"}
TIMEOUT = 90
PIP = [sys.executable, "-I", "-m", "pip", "--isolated",
       "--disable-pip-version-check", "--no-cache-dir"]


class TitleParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.titles = []
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.titles.append("")
            self.in_title = True

    def handle_data(self, data):
        if self.in_title:
            self.titles[-1] += data

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False


def html_title(html):
    parser = TitleParser()
    parser.feed(html)
    parser.close()
    if len(parser.titles) != 1 or parser.in_title:
        raise ValueError(f"产物应恰有一个完整的 <title>，匹配到 {len(parser.titles)} 个起始标签")
    return parser.titles[0]


def _run(argv, cwd, record, pythonpath=None, payload=None, allowed=(0,)):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "GIT_"))}
    env.update(PIP_CONFIG_FILE=os.devnull, PYTHONUTF8="1")
    if pythonpath is not None:
        env["PYTHONPATH"] = str(pythonpath)
    record.update(argv=argv, cwd=str(cwd), returncode=None)
    try:
        proc = subprocess.run(argv, cwd=cwd, env=env, input=payload or "",
                              capture_output=True, encoding="utf-8", errors="replace",
                              timeout=TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"命令超时（{TIMEOUT} 秒）") from exc
    record.update(returncode=proc.returncode, stdout=proc.stdout[-2000:],
                  stderr=proc.stderr[-2000:])
    if proc.returncode not in allowed:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise ValueError(f"命令退出码 {proc.returncode}，{detail[-600:]}")


def _install(folder, member, log):
    """Build offline. Install into a fresh import directory, never into the host."""
    build = log["build"] = {}
    _run(PIP + ["wheel", "--no-deps", "--no-index", "--no-build-isolation",
                "--wheel-dir", "wheels", "./project"], folder, build)
    wheels = list((folder / "wheels").glob("*.whl"))
    if len(wheels) != 1:
        raise ValueError(f"预期构建一个 wheel，实际得到 {len(wheels)} 个")
    log["filename"] = wheels[0].name
    with ZipFile(wheels[0]) as archive:
        present = member in archive.namelist()
    install = log["install"] = {}
    _run(PIP + ["install", "--no-deps", "--no-index", "--no-compile",
                "--target", "installed", str(wheels[0])], folder, install)
    return present


def _observe(folder, number, check, marker, record):
    # -S excludes site-packages. The fresh cwd contains no source or stale output.
    cwd = folder / f"run-{number}"
    cwd.mkdir()
    cmd = record["command"] = {}
    _run([sys.executable, "-B", "-S", *check.argv[1:]], cwd, cmd, folder / "installed")
    path = cwd / check.artifact
    if not path.is_file() or not path.resolve().is_relative_to(cwd.resolve()):
        raise ValueError(f"输出目录中找不到产物 {check.artifact}")
    data = path.read_bytes()
    record["sha256"] = hashlib.sha256(data).hexdigest()
    html = data.decode("utf-8")
    value = html_title(html)
    record.update(value=value, marker_count=value.count(marker),
                  artifact_marker_count=html.count(marker))


def _ignore(directory, names):
    skip = shutil.ignore_patterns(".git", ".venv", "__pycache__", "*.egg-info",
                                  "build", "dist", "*.pyc")(directory, names)
    for name in set(names) - skip:
        if (Path(directory) / name).is_symlink():
            raise ValueError(f"构建目录含符号链接，无法保证副本独立：{Path(directory) / name}")
    return skip


def _issue(row, status, kind, message):
    row["issues"].append({"kind": kind, "message": message})
    if row["status"] == "pass" or status == "error":
        row["status"] = status


def _script(edge, root, tmp, row):
    row.update(target=edge.target, check=edge.check, nodes={}, dependencies=[])
    if tmp.is_relative_to(root):
        raise ValueError("请将临时目录 TMPDIR 设在被测项目以外")
    copy = tmp / "project"
    shutil.copytree(root, copy, ignore=_ignore)
    payload = {}
    nodes = [("source", edge.source), ("target", edge.target)]
    nodes.extend((None, spec) for spec in edge.watch)
    index = DependencyIndex(copy)
    for side, spec in nodes:
        filename, selector = split_node(spec)
        try:
            path = copy / filename
            if side is None and not selector:
                if not path.is_file():
                    raise ValueError(f"监视文件不存在 {filename}")
                continue
            text, digest, _ = fingerprint(path.read_bytes().decode("utf-8"), selector,
                                          infer_dependencies=False)
            links = index.links(spec, include_local=True)
        except (OSError, ValueError) as exc:
            _issue(row, "review", "node", f"{spec} 定位失败，{exc}")
            return
        row["nodes"][side or spec] = digest
        for key, link in links.items():
            row["dependencies"].append({"owner": spec, "node": key, **link})
        if side:
            payload[side] = {"spec": spec, "text": text}
    command = row["command"] = {}
    try:
        runner = Path(__file__).resolve().with_name("_run_check.py")
        _run([sys.executable, "-B", str(runner), edge.check], copy, command, pythonpath=copy,
             payload=json.dumps(payload, ensure_ascii=False), allowed=(0, 1, 3))
    except (OSError, ValueError) as exc:
        _issue(row, "error", "script_error", f"检查脚本无法完成，{exc}")
        return
    if command["returncode"] == 1:
        _issue(row, "fail", "script_failed", "检查脚本报告关系不成立")
    elif command["returncode"] == 3:
        _issue(row, "review", "script_review", "检查脚本请求人工复核")


def _verify(edge, root, tmp, row):
    row.update(wheel={"member": edge.wheel_member}, builds={})
    project = root / edge.project
    if not project.is_dir() or project.resolve() != project.absolute():
        raise ValueError(f"需要真实的项目目录 {edge.project}")
    if tmp.is_relative_to(project):
        raise ValueError("请将临时目录 TMPDIR 设在被测项目以外")
    original = tmp / "baseline/project"
    modified = tmp / "modified/project"
    shutil.copytree(project, original, ignore=_ignore)
    relative = Path(edge.source).relative_to(edge.project)
    if not (original / relative).is_file():
        _issue(row, "review", "source_missing", f"源文件不存在，请更新关系 {edge.source}")
        return
    text = (original / relative).read_bytes().decode("utf-8")
    start = text.find(edge.anchor)
    if start == -1 or text.find(edge.anchor, start + 1) != -1:
        matches = "找不到" if start == -1 else "匹配多处"
        _issue(row, "review", "anchor", f"锚点{matches}，请更新关系 anchor={edge.anchor!r}")
        return

    marker = row["marker"] = "RELCHECK_" + uuid.uuid4().hex
    shutil.copytree(original, modified)
    replacement = edge.replacement.replace("{marker}", marker)
    (modified / relative).write_bytes(text.replace(edge.anchor, replacement, 1).encode("utf-8"))

    for variant, label in VARIANTS.items():
        folder = tmp / variant
        log = row["builds"][variant] = {}
        try:
            present = _install(folder, edge.wheel_member, log)
        except (OSError, ValueError, BadZipFile) as exc:
            stage = "安装" if "install" in log else "构建"
            _issue(row, "error", "wheel_error", f"{label} wheel {stage}失败，{exc}")
            return
        row["wheel"][variant] = present
        if not present:
            _issue(row, "fail", "wheel_missing", f"{label} wheel 缺少 {edge.wheel_member}")

    for index, check in enumerate(edge.checks, 1):
        evidence = {"argv": list(check.argv), "artifact": check.artifact,
                    "field": check.field, "expected": check.marker_count, "status": "pass"}
        row["checks"].append(evidence)
        for variant, label in VARIANTS.items():
            record = evidence[variant] = {}
            try:
                _observe(tmp / variant, index, check, marker, record)
            except (OSError, ValueError) as exc:
                evidence["status"] = "error"
                record["error"] = str(exc)
                _issue(row, "error", "run_error", f"场景 {index} {label}，{exc}")
        if evidence["status"] == "error":
            continue
        before, after = evidence["baseline"], evidence["modified"]
        if before["artifact_marker_count"]:
            evidence["status"] = "error"
            _issue(row, "error", "baseline_marker", f"场景 {index} 原版产物已含本次标记")
        elif after["marker_count"] != check.marker_count:
            evidence["status"] = "fail"
            if check.marker_count == 0:
                kind, message = "leak", "标记扩散到了负场景"
            elif after["marker_count"] == 0 and after["artifact_marker_count"]:
                kind, message = "wrong_field", "产物含标记，但标题没有标记"
            elif after["marker_count"] == 0 and row["wheel"]["modified"]:
                kind, message = "count_mismatch", "资源在 wheel 内，指定标题未出现标记"
            else:
                kind, message = "count_mismatch", "标题标记数量不符合预期"
            _issue(row, "fail", kind, f"场景 {index} {message}")


def verify(edge, root: Path) -> dict:
    row = {
        "id": edge.id, "source": edge.source, "probe": edge.probe,
        "watch": list(edge.watch), "status": "pass", "issues": [],
        "checks": [],
    }
    try:
        with TemporaryDirectory(prefix="relcheck-") as temp:
            run_probe = _script if isinstance(edge, ScriptEdge) else _verify
            run_probe(edge, root.resolve(), Path(temp).resolve(), row)
    except (OSError, ValueError) as exc:
        _issue(row, "error", "prepare", f"准备副本失败，{exc}")
    return row
