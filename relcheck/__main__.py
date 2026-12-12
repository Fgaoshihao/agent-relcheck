import argparse
import os
from pathlib import Path
import shlex
import sys
from time import perf_counter
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import costs, integration
from .config import parse_config
from .planner import add_parser, run_plan
from .probe import verify
from .registration import create
from .report import output, summarize


def _collect(args, report, snapshot):
    config = args.config.absolute()
    root = config.parent.resolve()
    command = ["python3", "-m", "relcheck", args.action]
    if args.config != Path("relations.toml"):
        command += ["--config", str(args.config)]

    if args.staged:
        from .staged import prepare
        if config.name != "relations.toml":
            raise ValueError("--staged 只支持名为 relations.toml 的清单")
        selection = prepare(root, snapshot)
        edges, reasons = selection.edges, selection.reasons
        report.update(changes=selection.changes, reviews=selection.reviews,
                      unmapped=selection.unmapped, skipped=selection.skipped)
        root = selection.root
    else:
        edges = parse_config(config.read_text(encoding="utf-8"))
        if not edges:
            raise ValueError("清单没有任何关系")
        if args.edge is not None:
            edges = [edge for edge in edges if edge.id == args.edge]
            if not edges:
                raise ValueError(f"未找到关系 {args.edge!r}")
        reasons = {e.id: ["指定关系" if args.edge else "工作区全量"] for e in edges}

    for edge in edges:
        started = perf_counter()
        rerun = command + (["--staged"] if args.staged else ["--edge", edge.id])
        if args.action == "calibrate":
            from .calibration import calibrate
            cases = args.cases or root / "faults.toml"
            row = calibrate(edge, root, cases)
            reasons[edge.id] = [f"校准检查脚本，故障集 {cases}"]
            if args.cases:
                rerun += ["--cases", str(args.cases)]
        else:
            row = verify(edge, root)
        row.update(reasons=reasons[edge.id], rerun=shlex.join(rerun),
                   elapsed_ms=round((perf_counter() - started) * 1000, 2))
        if edge.id in report["reviews"] and row["status"] == "pass":
            row["status"] = "review"
        report["results"].append(row)

    selected = {e.id for e in edges}
    for name, reason in report["reviews"].items():
        if name not in selected:
            report["results"].append({
                "id": name, "source": "", "status": "review", "reasons": [reason],
                "issues": [], "checks": [], "rerun": shlex.join(command + ["--staged"]),
            })


def main(argv=None):
    parser = argparse.ArgumentParser(prog="relcheck", description="验证文件与安装后产物之间的关系")
    commands = parser.add_subparsers(dest="action", required=True)
    add_parser(commands)
    costs.add_parser(commands)
    integration.add_parser(commands)
    add = commands.add_parser("create", help="登记一条由项目内 Python 脚本验证的关系")
    add.add_argument("source")
    add.add_argument("target")
    add.add_argument("check")
    add.add_argument("--id")
    add.add_argument("--watch", action="append", default=[], metavar="NODE",
                     help="额外监视的文件或片段，可重复传入")
    add.add_argument("--config", type=Path, default=Path("relations.toml"))
    check = commands.add_parser("verify", help="从当前工作区或 Git 暂存区运行验收")
    calibration = commands.add_parser("calibrate", help="用已知错误样例校准检查脚本")
    calibration.set_defaults(staged=False)
    calibration.add_argument("--edge", required=True, metavar="ID")
    calibration.add_argument("--cases", type=Path, help="故障集路径，默认与清单同目录的 faults.toml")
    for sub in (check, calibration):
        sub.add_argument("--config", type=Path, default=Path("relations.toml"), help="关系清单路径")
        sub.add_argument("--brief", action="store_true", help="成功只报汇总，失败保留定位证据")
        sub.add_argument("--json", nargs="?", const="-", metavar="PATH",
                         help="另存 JSON 报告，省略路径时仅向标准输出写 JSON")
    mode = check.add_mutually_exclusive_group()
    mode.add_argument("--edge", metavar="ID", help="只复跑指定工作区关系")
    mode.add_argument("--staged", action="store_true", help="按 Git 暂存区快照选边并验收")
    args = parser.parse_args(argv)
    actions = {"plan": run_plan, "record": costs.run_record, "setup": integration.run_setup}
    if args.action in actions:
        try:
            return actions[args.action](args)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
    if args.action == "create":
        try:
            name = create(args.source, args.target, args.check, id=args.id,
                          config=args.config, watch=args.watch)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
        print(f"已登记 {name}，请运行 verify 验证，准备好故障样例后可运行 calibrate。")
        return 0
    source = "staged" if args.staged else "worktree"
    report = {"mode": "calibrate" if args.action == "calibrate" else source,
              "config": str(args.config), "run_id": uuid4().hex,
              "changes": [], "reviews": {}, "unmapped": [], "skipped": {}, "results": []}
    if os.environ.get("GITHUB_SHA"):
        report["ci_commit"] = os.environ["GITHUB_SHA"]
    started = perf_counter()
    try:
        with TemporaryDirectory(prefix="relcheck-index-") as temp:
            _collect(args, report, Path(temp))
    except (ValueError, OSError) as exc:
        report["error"] = str(exc)
    report["elapsed_ms"] = round((perf_counter() - started) * 1000, 2)
    report["exit_code"] = summarize(report)
    try:
        output(report, args.json, brief=args.brief)
    except OSError as exc:
        print(f"[运行错误] 无法写报告，{exc}", file=sys.stderr)
        return 2
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
