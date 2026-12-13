"""Unified command line for the TOML manifest and the persistent graph."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from relcheck import git, hook, manifest_cli
from relcheck.engine import Engine, EngineError
from relcheck.model import EXIT_NEEDS_HUMAN, CheckType, Kind
from relcheck.store import StoreError


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="relcheck",
                                description="Catch broken relationships between files.")
    p.add_argument("-C", dest="root", default=None, help="graph commands only: repository directory")
    sub = p.add_subparsers(dest="cmd", required=True)

    manifest_cli.add_commands(sub)
    for command in sub.choices.values():
        command.set_defaults(manifest=True)

    s = sub.add_parser("init", help="track files, discover edges, install the pre-commit hook")
    s.add_argument("--no-discover", action="store_true", help="skip edge discovery")
    s.add_argument("--no-llm", action="store_true", help="skip LLM discovery")
    s.add_argument("--no-hook", action="store_true", help="do not install the pre-commit hook")

    s = sub.add_parser("check", help="diff against the last checked state and run fired checks")
    s.add_argument("--json", action="store_true", help="machine-readable results")
    s.add_argument("--staged", action="store_true",
                   help="check the staged content against HEAD (what the pre-commit hook does)")

    s = sub.add_parser("link", help="record an edge between two sections")
    s.add_argument("frm", metavar="FROM", help="path:10-18, path:10, path::symbol or path")
    s.add_argument("to", metavar="TO")
    s.add_argument("--kind", required=True, choices=[k.value for k in Kind])
    s.add_argument("--check", dest="check_type", choices=[c.value for c in CheckType],
                   help="check type (default: executable with --spec, else llm)")
    s.add_argument("--spec", help="static: exists; executable: command; llm: rubric")
    s.add_argument("--non-blocking", action="store_true", help="a failure only warns")
    s.add_argument("--source", default="agent", choices=["agent", "human"])

    s = sub.add_parser("unlink", help="remove an edge")
    s.add_argument("edge")

    s = sub.add_parser("relink", help="move one or both ends of an edge")
    s.add_argument("edge")
    s.add_argument("--from", dest="frm")
    s.add_argument("--to")

    s = sub.add_parser("hook", help="run the check as the pre-commit hook does")
    s.add_argument("--install", action="store_true", help="install the pre-commit shim and exit")

    s = sub.add_parser("report", help="show the latest human report")
    s.add_argument("--path", action="store_true", help="print only its path")
    return p


def _root(arg: str) -> Path:
    try:
        return git.repo_root(arg)
    except git.GitError:
        raise EngineError(f"{Path(arg).resolve()} is not inside a git repository")


def main(argv: Optional[Sequence[str]] = None) -> int:
    # Windows pipes (including Git hooks) otherwise use the system code page.
    # Leave streams supplied by in-process callers alone.
    if argv is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors=stream.errors)
    parser = _parser()
    args = parser.parse_args(argv)
    if getattr(args, "manifest", False):
        if args.root is not None:
            parser.error("TOML commands use --config PATH instead of -C")
        return manifest_cli.run(args, parser)
    if sys.version_info < (3, 10):
        parser.error("graph commands require Python 3.10+")
    args.root = args.root or "."
    try:
        return _dispatch(args)
    except (EngineError, StoreError, git.GitError, hook.HookInstallError) as e:
        print(f"relcheck: {e}", file=sys.stderr)
        return EXIT_NEEDS_HUMAN


def _dispatch(args: argparse.Namespace) -> int:
    root = _root(args.root)
    eng = Engine(root)

    if args.cmd == "init":
        index, graph, added = eng.init(discover=not args.no_discover, use_llm=not args.no_llm)
        print(f"Tracking {len(index.files)} files; {added} new edges "
              f"({len(graph.edges)} total).")
        if not args.no_hook:
            try:
                print(f"Pre-commit hook: {hook.install_hook(root)}")
            except hook.HookInstallError as e:
                print(f"note: {e}", file=sys.stderr)
        return 0

    if args.cmd == "check":
        run = eng.check_staged() if args.staged else eng.check()
        sys.stdout.write(run.json_text() + "\n" if args.json else run.agent_text())
        return run.exit_code

    if args.cmd == "hook":
        if args.install:
            print(f"Pre-commit hook: {hook.install_hook(root)}")
            return 0
        return hook.run_hook(root)

    if args.cmd == "link":
        e = eng.link(args.frm, args.to, args.kind, args.check_type, args.spec,
                     blocking=not args.non_blocking, source=args.source)
        print(f"Linked {e.id}: {e.from_} -> {e.to} [{e.kind.value}] {e.check.type.value}: {e.check.spec}")
        if e.check.type is CheckType.LLM and not eng.config().llm.provider:
            print("note: no LLM provider in .relcheck/config.json; this check will require "
                  "human review when triggered", file=sys.stderr)
        return 0

    if args.cmd == "unlink":
        e = eng.unlink(args.edge)
        print(f"Unlinked {e.id}")
        return 0

    if args.cmd == "relink":
        e = eng.relink(args.edge, args.frm, args.to)
        print(f"Relinked {e.id}; it runs on the next `relcheck check`.")
        return 0

    if args.cmd == "report":
        path = eng.latest_report()
        if path is None:
            print("No human report yet.")
            return 0
        print(path.relative_to(root).as_posix() if args.path else path.read_text(encoding="utf-8"))
        return 0

    raise EngineError(f"unknown command {args.cmd}")  # pragma: no cover
