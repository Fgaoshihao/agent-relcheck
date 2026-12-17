import json
import os
from pathlib import Path
import shlex
import sys
from time import perf_counter
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import catalog, git, integration
from .checks.review import review_outline
from .config import parse_config
from .probe import verify
from .engine import EngineError
from .model import CheckType, Kind
from .report import output, summarize
from .store import Store, StoreError

ERRORS = (OSError, ValueError, git.GitError, EngineError, StoreError)


def _collect_manifest(args, report, snapshot, *, allow_empty=False):
    config = args.config.absolute()
    root = config.parent.resolve()
    command = ["python3", "-m", "relcheck", args.cmd]
    if args.config != Path("relations.toml"):
        command += ["--config", str(args.config)]

    if args.staged:
        from .staged import prepare
        if config.name != "relations.toml":
            raise ValueError("--staged 只支持名为 relations.toml 的清单")
        selection = prepare(root, snapshot, allow_empty=allow_empty)
        edges, reasons = selection.edges, selection.reasons
        report.update(changes=selection.changes, reviews=selection.reviews,
                      unmapped=selection.unmapped, skipped=selection.skipped)
        root = selection.root
    else:
        edges = parse_config(config.read_text(encoding="utf-8"))
        if not edges and not allow_empty:
            raise ValueError("清单没有任何关系")
        if args.edge is not None:
            edges = [edge for edge in edges if edge.id == args.edge]
            if not edges:
                raise ValueError(f"未找到关系 {args.edge!r}")
        reasons = {e.id: ["指定关系" if args.edge else "工作区全量"] for e in edges}

    for edge in edges:
        started = perf_counter()
        edge_id = "toml:" + edge.id if allow_empty else edge.id
        rerun = command + (["--staged"] if args.staged else ["--edge", edge_id])
        row = verify(edge, root)
        row.update(backend="toml", reasons=reasons[edge.id], rerun=shlex.join(rerun),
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


def _collect_graph(args, report, edge):
    """Preserve graph evidence and exit semantics in the shared report."""
    eng = catalog.engine(args.config.parent.resolve())
    start = perf_counter()
    run = eng.check_staged() if args.staged else eng.check(
        select={edge} if edge is not None else None, force=edge is None)
    report["graph"] = {"elapsed_ms": round((perf_counter() - start) * 1000, 2),
                       "notes": run.notes, "report": run.pointer, "exit_code": run.exit_code}
    command = ["python3", "-m", "relcheck", "verify"]
    if args.config != Path("relations.toml"):
        command += ["--config", str(args.config)]
    for item in json.loads(run.json_text()):
        name = "graph:" + item["edge"]
        e = next(e for e in run.graph.edges if e.id == item["edge"])
        issue = " ".join(part for part in (item["message"],
                 f"预期 {item['expected']}" if item["expected"] is not None else "",
                 f"实际 {item['actual']}" if item["actual"] is not None else "",
                 item["hint"]) if part)
        status = "review" if item["status"] == "needs_human" else item["status"]
        if status == "review":
            report["reviews"][name] = issue
        report["results"].append({
            "id": name, "backend": "graph", "status": status, "probe": e.check.type.value,
            "source": catalog.location(run.graph.section(e.from_)),
            "target": catalog.location(run.graph.section(e.to)), "check": e.check.spec,
            "watch": [catalog.location(run.graph.section(sid)) for sid in e.watch],
            "checks": [], "dependencies": [], "evidence": item,
            "issues": [] if status == "pass" else [{"message": issue}],
            "reasons": ["暂存区触发" if args.staged else "指定关系" if edge else "工作区全量"],
            "rerun": shlex.join(command + (["--staged"] if args.staged else ["--edge", name])),
        })


def _collect(args, report, snapshot):
    manifest, graph = catalog.sources(args.config, args.staged)
    graph_edge = None
    if args.edge is not None:
        backend, key = catalog.resolve(args.edge, args.config)
        if backend == "graph":
            manifest, graph, graph_edge = False, True, key
        else:
            graph, manifest, args.edge = False, True, key
    # A broken store must not silently hide the other backend's failures.
    errors = []
    if manifest or not graph:
        try:
            _collect_manifest(args, report, snapshot, allow_empty=graph)
        except ERRORS as exc:
            errors.append(str(exc))
    if graph:
        try:
            _collect_graph(args, report, graph_edge)
        except ERRORS as exc:
            errors.append(str(exc))
    if errors:
        report["error"] = " / ".join(errors)


def add_commands(commands):
    """Register the manifest workflow without requiring a Git repository."""
    integration.add_parser(commands)
    add = commands.add_parser("create", help="登记 Python 脚本关系或指定 --type 建立图关系")
    add.add_argument("source", help="图端点用 path:10-18、path:10、file.py::func 或文件路径")
    add.add_argument("target", help="另一端的片段或文件")
    add.add_argument("check", help="脚本路径、--type executable 的命令，或 --type review 的设计前提与复核问题")
    add.add_argument("--id")
    add.add_argument("--type", dest="check_type", default="python-check",
                     choices=["python-check"] + [c.value for c in CheckType])
    add.add_argument("--kind", choices=[k.value for k in Kind], default="contract")
    add.add_argument("--watch", action="append", default=[], metavar="NODE",
                     help="清单、executable 或 review 图关系的额外触发片段，可重复传入")
    add.add_argument("--config", type=Path, default=Path("relations.toml"))
    listing = commands.add_parser("list", help="查看所有已登记关系及其完整 ID")
    format_group = listing.add_mutually_exclusive_group()
    format_group.add_argument("--json", action="store_true")
    format_group.add_argument("--outline", action="store_true", help="附上复核涉及的 Python 文件的函数行号")
    change = commands.add_parser("update", help="按 ID 更新关系端点或检查")
    change.add_argument("--from", dest="source")
    change.add_argument("--to", dest="target")
    change.add_argument("--check")
    watch = change.add_mutually_exclusive_group()
    watch.add_argument("--watch", action="append", help="替换监视列表，可重复指定")
    watch.add_argument("--clear-watch", action="store_true")
    remove = commands.add_parser("delete", help="只删除关系，保留源文件、目标与脚本")
    for sub in (listing, change, remove):
        if sub is not listing:
            sub.add_argument("edge")
        sub.add_argument("--config", type=Path, default=Path("relations.toml"))
    check = commands.add_parser("verify", help="从当前工作区或 Git 暂存区运行验收")
    check.add_argument("--config", type=Path, default=Path("relations.toml"), help="关系清单路径")
    check.add_argument("--brief", action="store_true", help="成功只报汇总，失败保留定位证据")
    check.add_argument("--json", nargs="?", const="-", metavar="PATH",
                       help="另存 JSON 报告，省略路径时仅向标准输出写 JSON")
    mode = check.add_mutually_exclusive_group()
    mode.add_argument("--edge", metavar="ID", help="只复跑指定工作区关系")
    mode.add_argument("--staged", action="store_true", help="按 Git 暂存区快照选边并验收")


def run(args, parser):
    if args.cmd == "setup":
        try:
            return integration.run_setup(args)
        except ERRORS as exc:
            parser.error(str(exc))
    if args.cmd in ("create", "list", "update", "delete"):
        try:
            if args.cmd == "list":
                rows = catalog.list_relations(config=args.config, symbols=not args.json)
                if args.json:
                    print(json.dumps(rows, ensure_ascii=False))
                else:
                    for r in rows:
                        print(f"{r['id']}  {r['source']} → {r['target']}  [{r['type']}]")
                        if r["type"] == "review":
                            print("  " + " ".join(r["check"].split()))
                        if r.get("watch"):
                            print("  watch " + ", ".join(r["watch"]))
                    print(f"共 {len(rows)} 条关系。")
                    if args.outline and catalog.sources(args.config)[1]:
                        root = args.config.parent
                        for line in review_outline(root, Store(root).load_graph()):
                            print(line)
                return 0
            if args.cmd == "create":
                name = catalog.create(args.source, args.target, args.check, id=args.id,
                                      config=args.config, watch=args.watch,
                                      check_type=args.check_type, kind=args.kind)
                if args.check_type == "review":
                    print(f"已记录 {name} 的设计前提。片段变化后运行 relcheck check 查看复核问题。")
                elif name.startswith("graph:"):
                    print(f"已登记 {name}，下次 relcheck check 将自动首验。")
                else:
                    print(f"已登记 {name}，请运行 verify 验证。")
            elif args.cmd == "update":
                name = catalog.update(args.edge, source=args.source, target=args.target,
                                      check=args.check, watch=[] if args.clear_watch else args.watch,
                                      config=args.config)
                if name.startswith("graph:"):
                    print(f"已更新 {name}，下次 relcheck check 将自动复验。")
                else:
                    print(f"已更新 {name}，请运行 verify 验证。")
            else:
                name = catalog.delete(args.edge, config=args.config)
                print(f"已删除关系 {name}，保留相关文件。")
            args.event_id = name
        except ERRORS as exc:
            parser.error(str(exc))
        return 0
    report = {"mode": "staged" if args.staged else "worktree",
              "config": str(args.config), "run_id": uuid4().hex,
              "changes": [], "reviews": {}, "unmapped": [], "skipped": {}, "results": []}
    if os.environ.get("GITHUB_SHA"):
        report["ci_commit"] = os.environ["GITHUB_SHA"]
    started = perf_counter()
    try:
        with TemporaryDirectory(prefix="relcheck-index-") as temp:
            _collect(args, report, Path(temp))
    except ERRORS as exc:
        report["error"] = str(exc)
    report["elapsed_ms"] = round((perf_counter() - started) * 1000, 2)
    report["exit_code"] = max(summarize(report), report.get("graph", {}).get("exit_code", 0))
    args.event_report = report
    try:
        output(report, args.json, brief=args.brief)
    except OSError as exc:
        print(f"[运行错误] 无法写报告，{exc}", file=sys.stderr)
        return 2
    return report["exit_code"]
