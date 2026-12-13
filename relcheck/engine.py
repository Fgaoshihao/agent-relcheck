"""The relcheck pipeline (WP10): views -> diff -> actions -> repair -> checks -> report.

Invariants kept between runs:

* Each view's baseline (`File.baselines`) is a git blob of its LF-normalised content at
  the last `check`, and every section's line range refers to that baseline.
* Every run moves all baselines forward and records what the diff did to each section
  (shift, edit, repair). An edge whose check did not pass stays STALE, so it runs again on
  the next `check` (and blocks the pre-commit hook) until it passes or a human resolves it.
* An orphan nobody could repair keeps `change == DELETED`; its edges report NEEDS_HUMAN on
  every run until `relink` or `unlink` resolves them.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

from relcheck import diff as diffmod
from relcheck import git
from relcheck.adapters.base import Adapter
from relcheck.adapters.binary import BinaryAdapter
from relcheck.adapters.markup import MarkupAdapter
from relcheck.adapters.office import OfficeAdapter
from relcheck.adapters.pdf import PdfAdapter
from relcheck.adapters.text import TextAdapter
from relcheck.checks.base import CheckContext, CheckRunner
from relcheck.checks.executable import ExecutableRunner
from relcheck.checks.llm_judge import LLMJudgeRunner
from relcheck.checks.static import StaticRunner
from relcheck.discovery.base import Discoverer
from relcheck.discovery.llm import LlmDiscoverer
from relcheck.discovery.office_xml import OfficeXmlDiscoverer
from relcheck.llm.client import LLMClient, get_client
from relcheck.model import (Action, Check, CheckType, Config, Edge, EdgeState, File, FileDiff,
                            Graph, Index, Kind, Result, Section, Source, Status,
                            exit_code)
from relcheck.repair import attempt_repair
from relcheck.repair.code import CodeRepairer, find_symbol
from relcheck.repair.llm import LLMRepairer
from relcheck.report.agent import format_agent_report, to_json
from relcheck.report.human import NEEDS_HUMAN, write_human_report
from relcheck.store import DIR_NAME, Store

# First match wins, so Office/PDF/markup come before the catch-all text adapter.
ADAPTERS: tuple[Adapter, ...] = (OfficeAdapter(), PdfAdapter(), MarkupAdapter(),
                                 BinaryAdapter(), TextAdapter())

RELCHECK_GITIGNORE = "mirror/\nstate/\nreports/\n"


class EngineError(Exception):
    """A user-facing error (bad arguments, missing setup)."""


def adapter_for(path: str) -> Optional[Adapter]:
    return next((a for a in ADAPTERS if a.supports(path)), None)


def _adapter_named(name: str) -> Adapter:
    for a in ADAPTERS:
        if a.name == name:
            return a
    raise EngineError(f"unknown adapter {name!r}")


def normalise(data: bytes) -> bytes:
    """UTF-8 text gets CRLF/CR -> LF (plan: Platforms); anything else is kept as is."""
    if b"\0" in data:
        return data
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    return text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")


def _text_lines(data: Optional[bytes]) -> list[str]:
    if not data or b"\0" in data:
        return []
    try:
        return normalise(data).decode("utf-8").split("\n")
    except UnicodeDecodeError:
        return []


def _slice(lines: list[str], rng: tuple[int, int]) -> str:
    a, b = rng
    return "\n".join(lines[max(a, 1) - 1:b])


def _fmt_range(rng: tuple[int, int]) -> str:
    return f"{rng[0]}" if rng[0] == rng[1] else f"{rng[0]}-{rng[1]}"


@dataclass
class RunResult:
    results: list[Result] = field(default_factory=list)
    graph: Graph = field(default_factory=Graph)
    human_report: Optional[Path] = None
    pointer: str = ""
    notes: list[str] = field(default_factory=list)   # e.g. files whose view failed to build

    @property
    def exit_code(self) -> int:
        return exit_code(r.status for r in self.results)

    def agent_text(self) -> str:
        text = format_agent_report(self.results, self.graph)
        extra = [n for n in self.notes]
        if self.pointer:
            extra.append(self.pointer)
        return text + ("\n".join(extra) + "\n" if extra else "")

    def json_text(self) -> str:
        return to_json(self.results)


class Engine:
    """One repository's relcheck state. `client` overrides the configured LLM (tests)."""

    def __init__(self, root: Path | str, client: Optional[LLMClient] = None,
                 now: Callable[[], datetime] = datetime.now):
        self.root = Path(root).resolve()
        self.store = Store(self.root)
        self._client = client
        self._client_built = client is not None
        self.now = now

    # -- setup ----------------------------------------------------------------
    @property
    def mirror_dir(self) -> Path:
        return self.store.dir / "mirror"

    def config(self) -> Config:
        return self.store.load_config()

    def client(self) -> Optional[LLMClient]:
        """The configured LLM client, or None when no provider is set or it can't be built."""
        if not self._client_built:
            self._client_built = True
            cfg = self.config().llm
            if cfg.provider:
                try:
                    self._client = get_client(cfg)
                except ValueError:
                    self._client = None
        return self._client

    def _require_init(self) -> None:
        if not self.store.exists():
            raise EngineError("no .relcheck/ here; run `relcheck init` first")

    def init(self, discover: bool = True, use_llm: bool = True) -> tuple[Index, Graph, int]:
        """Create `.relcheck/`, track every supported file, set baselines, discover edges.
        Safe to re-run: existing edges and baselines are kept. Returns (index, graph, new edges)."""
        self.store.init()
        gi = self.store.dir / ".gitignore"
        if not gi.exists():
            gi.write_text(RELCHECK_GITIGNORE, encoding="utf-8", newline="\n")
        if not self.store.config_path.exists():
            self.store.save_config(Config())
        index = self.store.load_index()
        graph = self.store.load_graph()
        self._refresh_index(index, set_missing_baselines=True)
        added = 0
        if discover:
            for d in self._discoverers(use_llm):
                secs, edges = d.discover(self.root, index.files, graph)
                graph.sections.extend(secs)
                graph.edges.extend(edges)
                added += len(edges)
        self.store.save_index(index)
        self.store.save_graph(graph)
        return index, graph, added

    def _discoverers(self, use_llm: bool) -> list[Discoverer]:
        ds: list[Discoverer] = [OfficeXmlDiscoverer()]
        if use_llm and self.client() is not None:
            ds.append(LlmDiscoverer(self.client(), self.config()))
        return ds

    # -- views ----------------------------------------------------------------
    def _candidate_paths(self) -> list[str]:
        prefix = DIR_NAME + "/"
        return [p for p in git.list_files(self.root)
                if not p.startswith(prefix) and adapter_for(p) is not None]

    def _build(self, path: str, adapter: Adapter) -> File:
        return adapter.build_views(self.root, path, self.mirror_dir)

    def _refresh_index(self, index: Index, set_missing_baselines: bool) -> list[str]:
        """Rebuild views of tracked files and add new files. Returns notes on failures.

        Baselines are only filled for views that have none when `set_missing_baselines`;
        `check` does that itself after diffing.
        """
        notes: list[str] = []
        present = set(self._candidate_paths())
        known = {f.path for f in index.files}
        for path in sorted(present - known):
            index.files.append(File(path, adapter_for(path).name))  # type: ignore[union-attr]
        for f in index.files:
            if not (self.root / f.path).exists():
                f.views = [v for v in f.views if (self.root / v).exists()] if f.adapter == "office" else []
                continue
            try:
                built = self._build(f.path, _adapter_named(f.adapter))
            except Exception as e:  # e.g. PDF without pypdf, corrupt zip
                notes.append(f"note: could not build view of {f.path}: {e}")
                continue
            f.views = built.views
            if set_missing_baselines:
                for v in f.views:
                    if v not in f.baselines:
                        f.baselines[v] = self._blob(v)
        return notes

    def _read_view(self, view: str) -> Optional[bytes]:
        p = self.root / view
        return p.read_bytes() if p.is_file() else None

    def _blob(self, view: str) -> Optional[str]:
        data = self._read_view(view)
        return None if data is None else git.hash_bytes(self.root, normalise(data))

    # -- check ----------------------------------------------------------------
    def check_staged(self) -> RunResult:
        """Check exactly what is about to be committed: the staged content against HEAD.

        Both snapshots are exported into a scratch repository (HEAD first, to take the
        baselines; then the git index). A versioned graph and its checks come from
        the index. Save successful state only if there are no local edits to it.
        """
        real = self.store.dir
        with tempfile.TemporaryDirectory(prefix="relcheck-staged-") as tmp:
            scratch = Path(tmp)
            git._run(scratch, ["init", "-q"])
            has_head = git.has_head(self.root)
            if has_head:
                git.export_head(self.root, scratch)
            base = Engine(scratch, now=self.now)
            had_store = base.store.exists()
            index = base.store.load_index()
            base._refresh_index(index, set_missing_baselines=False)
            for f in index.files:                  # baseline = the view at HEAD
                f.baselines = {v: b for v in f.views if (b := base._blob(v)) is not None}
            # Keep only the Git objects. A check removed from the index must
            # not survive from HEAD, even when it still exists in the worktree.
            for child in scratch.iterdir():
                if child.name == ".git":
                    continue
                if child.is_symlink() or not child.is_dir():
                    child.unlink()
                else:
                    shutil.rmtree(child)
            git.export_index(self.root, scratch)
            staged = Engine(scratch, client=self._client, now=self.now)
            if not had_store and not staged.store.exists():
                # Support a deliberately local, entirely unversioned .relcheck/.
                self._require_init()
                self._copy_store(real, staged.store.dir)
            if not staged.store.graph_path.is_file():
                raise EngineError("missing staged .relcheck/graph.json; stage the graph and its checks")
            staged.store.save_index(index)
            if not has_head:
                # With no previous commit all views are new, so no diff fires.
                graph = staged.store.load_graph()
                for edge in graph.edges:
                    edge.state = EdgeState.STALE
                staged.store.save_graph(graph)
            run = staged.check()
            if run.exit_code == 0 and not git._run(self.root, [
                "diff", "--name-only", "--", ".relcheck/graph.json", ".relcheck/index.json",
            ]):
                self._adopt_state(staged)
            if run.human_report is not None:
                dest = real / "reports"
                dest.mkdir(parents=True, exist_ok=True)
                kept = dest / run.human_report.name
                shutil.copyfile(run.human_report, kept)
                run.human_report = kept
                run.pointer = f"Human report: {kept.relative_to(self.root).as_posix()}"
        return run

    @staticmethod
    def _copy_store(src: Path, dst: Path) -> None:
        """Copy `.relcheck/` without its generated directories."""
        skip = {"mirror", "state", "reports"}
        dst.mkdir(parents=True, exist_ok=True)
        for child in src.iterdir():
            if child.name in skip or child.name.endswith(".tmp"):
                continue
            target = dst / child.name
            if child.is_dir():
                shutil.copytree(child, target, dirs_exist_ok=True)
            else:
                shutil.copyfile(child, target)

    def _adopt_state(self, staged: "Engine") -> None:
        """Save the scratch run's graph and index here; baseline blobs are copied into this repo's object db."""
        index = staged.store.load_index()
        for f in index.files:
            for v, blob in list(f.baselines.items()):
                if blob:
                    f.baselines[v] = git.hash_bytes(self.root, git.read_blob(staged.root, blob))
        self.store.save_index(index)
        self.store.save_graph(staged.store.load_graph())

    def check(self) -> RunResult:
        self._require_init()
        index = self.store.load_index()
        graph = self.store.load_graph()
        config = self.config()
        run = RunResult(graph=graph)
        run.notes += self._refresh_index(index, set_missing_baselines=False)

        # 1. diff every view against its baseline
        old_lines: dict[str, list[str]] = {}
        new_lines: dict[str, list[str]] = {}
        diffs: list[FileDiff] = []
        for f in index.files:
            views = list(dict.fromkeys([*f.baselines, *f.views]))
            for v in views:
                old = f.baselines.get(v)
                new = self._blob(v) if v in f.views else None
                if old is None and new is not None:
                    f.baselines[v] = new          # newly tracked view: nothing to compare yet
                    continue
                if old != new:
                    d = git.diff_blobs(self.root, old, new, v)
                    if d.hunks or d.binary_changed:
                        diffs.append(d)
                    old_lines[v] = _text_lines(git.read_blob(self.root, old)) if old else []
                if new is None:
                    f.baselines.pop(v, None)
                else:
                    f.baselines[v] = new

        def cur_lines(view: str) -> list[str]:
            if view not in new_lines:
                new_lines[view] = _text_lines(self._read_view(view))
            return new_lines[view]

        def base_lines(view: str) -> list[str]:
            return old_lines[view] if view in old_lines else cur_lines(view)

        # 2. map hunks to section actions (pending orphans keep their DELETED mark)
        pending = {s.id for s in graph.sections if s.change is Action.DELETED}
        live = [s for s in graph.sections if s.id not in pending]
        old_text = {s.id: _slice(base_lines(s.file), s.lines) for s in graph.sections}
        changes = diffmod.map_changes(live, diffs)
        diffmod.apply_changes(graph, changes)
        acted = {c.section_id: c.action for c in changes}

        # 3. repair orphans: code, then LLM, else a human
        orphan_notes: dict[str, tuple[str, str]] = {}
        threshold = config.llm.confidence_threshold
        llm_repairer = LLMRepairer(client=self.client()) if self.client() else None
        for s in graph.sections:
            if acted.get(s.id) is not Action.DELETED:
                continue
            edges = graph.edges_of(s.id)
            if not edges:
                continue
            edge = edges[0]
            outcome = attempt_repair(self.root, s, edge, old_text[s.id], CodeRepairer(),
                                     llm_repairer, threshold)
            if outcome.repair is not None:
                if outcome.repair.file:
                    s.file = outcome.repair.file
                s.lines = outcome.repair.new_lines
                s.change = Action.EDITED
                acted[s.id] = Action.EDITED
                run.notes.append(f"repaired orphan {s.id} -> {s.file}:{_fmt_range(s.lines)} "
                                 f"({outcome.repair.method})")
            else:
                orphan_notes[s.id] = (outcome.code_note, outcome.llm_note)

        # 4. fire edges: an endpoint was edited/deleted now, or the edge is still stale
        fired_now = {sid for sid, a in acted.items() if a in (Action.EDITED, Action.DELETED)}
        for e in graph.edges:
            if e.from_ in fired_now or e.to in fired_now:
                e.state = EdgeState.STALE

        # 5. run checks
        runners: dict[CheckType, CheckRunner] = {
            CheckType.STATIC: StaticRunner(),
            CheckType.EXECUTABLE: ExecutableRunner(),
            CheckType.LLM: LLMJudgeRunner(self.client()),
        }
        for e in graph.edges:
            if e.state is not EdgeState.STALE:
                continue
            r = self._run_edge(e, graph, runners, config, old_text, cur_lines, orphan_notes)
            if r.status is Status.FAIL and not e.check.blocking:
                r.status = Status.WARN
            e.state = EdgeState.SYNCED if r.status in (Status.PASS, Status.WARN) else EdgeState.STALE
            run.results.append(r)

        # 6. save and report
        self.store.save_index(index)
        self.store.save_graph(graph)
        if any(r.status in (*NEEDS_HUMAN, Status.WARN) for r in run.results):
            run.human_report, run.pointer = write_human_report(self.root, run.results, self.now())
        return run

    def _run_edge(self, e: Edge, graph: Graph, runners: dict[CheckType, CheckRunner],
                  config: Config, old_text: dict[str, str],
                  cur_lines: Callable[[str], list[str]],
                  orphan_notes: dict[str, tuple[str, str]]) -> Result:
        src, dst = graph.section(e.from_), graph.section(e.to)
        if src is None or dst is None:
            return Result(e.id, Status.ERROR, "edge points to a missing section", check=e.check.spec)
        orphans = [s for s in (src, dst) if s.change is Action.DELETED]
        if orphans:
            return self._orphan_result(e, orphans[0], orphan_notes.get(orphans[0].id))
        new_text = {s.id: _slice(cur_lines(s.file), s.lines) for s in (src, dst)}
        ctx = CheckContext(self.root, config, src, dst,
                           {s.id: old_text.get(s.id, new_text[s.id]) for s in (src, dst)}, new_text)
        try:
            return runners[e.check.type].run(e, ctx)
        except Exception as exc:  # runners must not raise; belt and braces
            return Result(e.id, Status.ERROR, f"check crashed: {exc}", check=e.check.spec)

    @staticmethod
    def _orphan_result(e: Edge, s: Section, notes: Optional[tuple[str, str]]) -> Result:
        code_note, llm_note = notes or ("unresolved from an earlier run", "unresolved from an earlier run")
        return Result(
            e.id, Status.NEEDS_HUMAN,
            f"Orphan: {s.file} lines {_fmt_range(s.lines)} was deleted or rewritten",
            check=e.check.spec,
            hint=f"code repair: {code_note}; LLM repair: {llm_note}",
            evidence={"section": s.id, "code_repair": code_note, "llm_repair": llm_note,
                      "resolve": [f"relcheck relink {e.id} --{'from' if s.id == e.from_ else 'to'} "
                                  f"{s.file}:<start>-<end>",
                                  f"relcheck unlink {e.id}"]})

    # -- graph edits ----------------------------------------------------------
    def resolve_ref(self, ref: str, index: Optional[Index] = None) -> tuple[str, tuple[int, int], Optional[str]]:
        """`path:10-18`, `path:10`, `path::symbol` or `path` -> (view, lines, symbol).

        `path` may be a tracked file or one of its view files. A whole-file ref covers
        every line of the view (binary: line 1).
        """
        index = index or self.store.load_index()
        symbol = None
        lines: Optional[tuple[int, int]] = None
        path = ref
        if "::" in ref:
            path, symbol = ref.split("::", 1)
        else:
            m = re.match(r"^(.*?):(\d+)(?:-(\d+))?$", ref)
            if m:
                path = m.group(1)
                a = int(m.group(2))
                lines = (a, int(m.group(3) or a))
        path = path.replace("\\", "/").lstrip("./") if not path.startswith(".relcheck") else path
        view = self._view_for(path, index)
        data = self._read_view(view)
        if data is None:
            raise EngineError(f"{view} does not exist")
        tl = _text_lines(data)
        n = max(1, len(tl) - (1 if tl and tl[-1] == "" else 0))
        if symbol:
            rng = find_symbol("\n".join(tl), symbol)
            if rng is None:
                raise EngineError(f"symbol {symbol!r} not found (or ambiguous) in {view}")
            lines = rng
            symbol = f"{Path(path).stem}::{symbol}"
        if lines is None:
            lines = (1, n if tl else 1)
        if lines[0] < 1 or lines[1] < lines[0] or (tl and lines[1] > n):
            raise EngineError(f"lines {lines[0]}-{lines[1]} are outside {view} (1-{n})")
        return view, lines, symbol

    def _view_for(self, path: str, index: Index) -> str:
        for f in index.files:
            if path in f.views:
                return path
        f = index.get(path)
        if f is None:
            if (self.root / path).is_file():
                raise EngineError(f"{path} is not tracked; run `relcheck init` to track new files")
            raise EngineError(f"{path} does not exist")
        if len(f.views) == 1:
            return f.views[0]
        main = [v for v in f.views if v.endswith(("word/document.xml", "content.xml"))]
        if len(main) == 1:
            return main[0]
        raise EngineError(f"{path} has several views; name one of: " + ", ".join(f.views))

    def _section(self, graph: Graph, view: str, lines: tuple[int, int], symbol: Optional[str]) -> Section:
        for s in graph.sections:
            if s.file == view and s.lines == lines and s.change is not Action.DELETED:
                return s
        s = Section(graph.new_id("s"), view, lines, symbol)
        graph.sections.append(s)
        return s

    def link(self, frm: str, to: str, kind: str, check_type: Optional[str] = None,
             spec: Optional[str] = None,
             blocking: bool = True, source: str = "agent") -> Edge:
        self._require_init()
        index, graph = self.store.load_index(), self.store.load_graph()
        try:
            k = Kind(kind)
        except ValueError:
            raise EngineError(f"unknown kind {kind!r}; one of: " + ", ".join(x.value for x in Kind))
        fv, fl, fs = self.resolve_ref(frm, index)
        tv, tl, ts = self.resolve_ref(to, index)
        ctype = CheckType(check_type) if check_type else (
            CheckType.EXECUTABLE if spec else CheckType.LLM)
        if spec is None:
            spec = ("exists" if ctype is CheckType.STATIC else
                    f"Both sections must stay consistent ({k.value} relationship).")
        if ctype is CheckType.EXECUTABLE:
            script = spec.split()[0]
            if script.endswith(".py") and not (self.root / script).is_file():
                raise EngineError(f"check script {script} does not exist")
        s1 = self._section(graph, fv, fl, fs)
        s2 = self._section(graph, tv, tl, ts)
        if s1.id == s2.id:
            raise EngineError("an edge needs two different sections")
        e = Edge(graph.new_id("e"), s1.id, s2.id, k, Source(source),
                 Check(ctype, spec, blocking))
        graph.edges.append(e)
        self.store.save_graph(graph)
        self._log(f"link {e.id} {s1.file}:{_fmt_range(s1.lines)} -> {s2.file}:{_fmt_range(s2.lines)} "
                  f"[{k.value}] {ctype.value}: {spec}")
        return e

    def unlink(self, edge_id: str) -> Edge:
        self._require_init()
        graph = self.store.load_graph()
        e = next((x for x in graph.edges if x.id == edge_id), None)
        if e is None:
            raise EngineError(f"no edge {edge_id}")
        graph.edges.remove(e)
        used = {sid for x in graph.edges for sid in (x.from_, x.to)}
        graph.sections = [s for s in graph.sections if s.id in used]
        self.store.save_graph(graph)
        self._log(f"unlink {edge_id}")
        return e

    def relink(self, edge_id: str, frm: Optional[str] = None, to: Optional[str] = None) -> Edge:
        """Point one or both ends of an edge at new sections. The edge goes stale, so the
        next `check` runs it."""
        self._require_init()
        if not frm and not to:
            raise EngineError("relink needs --from and/or --to")
        index, graph = self.store.load_index(), self.store.load_graph()
        e = next((x for x in graph.edges if x.id == edge_id), None)
        if e is None:
            raise EngineError(f"no edge {edge_id}")
        for ref, attr in ((frm, "from_"), (to, "to")):
            if not ref:
                continue
            view, lines, symbol = self.resolve_ref(ref, index)
            old = graph.section(getattr(e, attr))
            others = [x for x in graph.edges if x is not e and getattr(old, "id", None) in (x.from_, x.to)]
            if old is not None and not others:
                old.file, old.lines, old.symbol, old.change = view, lines, symbol, Action.EDITED
            else:
                setattr(e, attr, self._section(graph, view, lines, symbol).id)
        e.state = EdgeState.STALE
        used = {sid for x in graph.edges for sid in (x.from_, x.to)}
        graph.sections = [s for s in graph.sections if s.id in used]
        self.store.save_graph(graph)
        self._log(f"relink {edge_id} from={frm or '-'} to={to or '-'}")
        return e

    def _log(self, line: str) -> None:
        log = self.store.dir / "log.txt"
        with open(log, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(f"{self.now():%Y-%m-%d %H:%M:%S} {line}\n")

    # -- reports --------------------------------------------------------------
    def latest_report(self) -> Optional[Path]:
        reports = self.store.dir / "reports"
        files = sorted(reports.glob("*.md")) if reports.is_dir() else []
        return files[-1] if files else None
