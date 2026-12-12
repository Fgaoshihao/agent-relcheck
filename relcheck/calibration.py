"""Measure a script check against named counterexamples, independent of Git selection."""

from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .config import ScriptEdge, _path, _string, tomllib
from .probe import _ignore, _issue, verify


def _cases(path, edge, root):
    # Keep the same fault set usable for both the standalone example and the root project.
    try:
        base = path.resolve().parent.relative_to(root)
    except ValueError as exc:
        raise ValueError("故障集需放在被测项目目录内") from exc
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    faults = data.get("faults")
    if not isinstance(faults, list) or not faults:
        raise ValueError(f"{path} 需要非空的 [[faults]] 列表")
    names = set()
    for item in faults:
        if not isinstance(item, dict) or set(item) != {"id", "file", "before", "after"}:
            raise ValueError("每个故障需要 id、file、before 和 after")
        name = _string(item["id"], "faults.id")
        if name in names:
            raise ValueError(f"重复故障 id {name}")
        names.add(name)
        target = base / _path(item["file"], f"{name}.file")
        if target == Path(edge.check):
            raise ValueError(f"{name} 不应修改检查脚本本身")
        item["file"] = target.as_posix()
        before = _string(item["before"], f"{name}.before")
        if not isinstance(item["after"], str) or item["after"] == before:
            raise ValueError(f"{name}.after 必须是与 before 不同的字符串")
    return faults


def _replay(root, edge, case):
    path = root / case["file"]
    original = path.read_bytes()
    text = original.decode("utf-8")
    before = case["before"]
    pos = text.find(before)
    if pos < 0 or text.find(before, pos + 1) >= 0:
        raise ValueError(f"{case['id']} 在 {case['file']} 中找不到唯一替换点")
    try:
        path.write_bytes(text.replace(before, case["after"], 1).encode("utf-8"))
        result = verify(edge, root)
    finally:
        path.write_bytes(original)
    outcome = {"pass": "missed", "fail": "caught"}.get(result["status"], "invalid")
    return {**case, "outcome": outcome, "command": result.get("command"),
            "issues": result["issues"]}


def calibrate(edge, root, path):
    if not isinstance(edge, ScriptEdge):
        raise ValueError("calibrate 目前只支持 python-check")
    root = root.resolve()
    faults = _cases(path, edge, root)
    with TemporaryDirectory(prefix="relcheck-faults-") as tmp:
        copy = Path(tmp).resolve() / "project"
        if copy.is_relative_to(root):
            raise ValueError("请将临时目录 TMPDIR 设在被测项目以外")
        shutil.copytree(root, copy, ignore=_ignore)
        row = verify(edge, copy)
        row["calibration"] = info = {"baseline": row["status"], "cases": [], "caught": 0,
                                      "total": len(faults)}
        if row["status"] != "pass":
            row["issues"].append({"kind": "baseline", "message": "原版未通过，未注入故障"})
            return row
        for case in faults:
            try:
                result = _replay(copy, edge, case)
            except (OSError, ValueError) as exc:
                result = {**case, "outcome": "invalid", "command": None,
                          "issues": [{"kind": "fault_setup", "message": str(exc)}]}
            info["cases"].append(result)
            if result["outcome"] == "caught":
                info["caught"] += 1
            elif result["outcome"] == "missed":
                _issue(row, "fail", "blind_spot", f"{case['id']} 在已知错误版本上仍然通过")
            else:
                reason = "、".join(issue["message"] for issue in result["issues"])
                _issue(row, "error", "invalid_case", f"{case['id']} 无法判定，{reason}")
        return row
