"""The relcheck pipeline (WP10): views -> diff -> actions -> repair -> checks -> report.

Invariants kept between runs:

* Each view's baseline (`File.baselines`) is a git blob of its LF-normalised content at
  the last `check`. New sections can refer to a newer registration snapshot for one run.
* Every run moves all baselines forward and records what the diff did to each section
  (shift, edit, repair). An edge whose check did not pass stays STALE, so it runs again on
  the next `check` (and blocks the pre-commit hook) until it passes or a human resolves it.
* An orphan nobody could repair keeps `change == DELETED`; its edges report NEEDS_HUMAN on
  every run until `relink` or `unlink` resolves them.
"""
from __future__ import annotations

import hashlib
import os
import re
import shlex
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
from relcheck.checks.review import review_path_notes, review
from relcheck.checks.static import StaticRunner
from relcheck.discovery.base import Discoverer
from relcheck.discovery.llm import LlmDiscoverer
from relcheck.discovery.office_xml import OfficeXmlDiscoverer
from relcheck.llm.cache import JudgeCache
from relcheck.llm.client import LLMClient, get_client
from relcheck.model import (Action, Check, CheckType, Config, Edge, EdgeState, File, FileDiff,
                            Graph, Index, Kind, Result, Section, Source, Status,
                            exit_code)
from relcheck.repair import attempt_repair
from relcheck.repair.code import CodeRepairer, find_symbol
from relcheck.repair.llm import LLMRepairer
from relcheck.report.agent import LOCATION_LIMIT, format_agent_report, to_json, untriggered_changes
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
    if b"\r" not in data or b"\0" in data:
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


def _definitions(graph: Graph) -> dict[str, tuple]:
    """Compare contract data, ignoring runtime edge and section states."""
    sections = {s.id: (s.file, s.lines, s.symbol) for s in graph.sections}
    return {e.id: (e.kind, e.source, e.check, e.section_ids,
                   tuple(sections.get(sid) for sid in e.section_ids)) for e in graph.edges}


def _check_file(check: Check) -> Optional[str]:
    """Recognize a direct script or the script in a Python invocation."""
    if check.type is CheckType.STATIC and check.spec.strip().startswith("exists:"):
        return Path(check.spec.strip().partition(":")[2]).as_posix()
    if check.type is not CheckType.EXECUTABLE:
        return None
    try:
        args = shlex.split(check.spec, posix=os.name != "nt")
    except ValueError as exc:
        raise EngineError(f"invalid check command: {exc}") from exc
    if not args or not args[0]:
        raise EngineError("empty check command")
    if re.fullmatch(r"python[0-9.]*(?:\.exe)?", Path(args[0]).name, re.IGNORECASE):
        for arg in args[1:]:
            if arg in ("-m", "-c"):
                return None
            if not arg.startswith("-"):
                return Path(arg).as_posix() if arg.endswith(".py") else None
        return None
    return Path(args[0]).as_posix()


@dataclass
class RunResult:
    results: list[Result] = field(default_factory=list)
    graph: Graph = field(default_factory=Graph)
    human_report: Optional[Path] = None
    pointer: str = ""
    notes: list[str] = field(default_factory=list)   # e.g. files whose view failed to build
    section_triggers: set[str] = field(default_factory=set)

    @property
    def exit_code(self) -> int:
        return exit_code(r.status for r in self.results)

    def agent_text(self) -> str:
        text = format_agent_report(self.results, self.graph)
        extra = [n for n in self.notes]
        if self.pointer and (not self.results or any(not r.evidence.get("review") for r in self.results)):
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
        self._judge_cache = JudgeCache(self.root)
        self.now = now

    # -- setup ----------------------------------------------------------------
    @property
    def mirror_dir(self) -> Path:
        return self.store.dir / "mirror"

    def config(self) -> Config:
        return self.store.load_config()

    def client(self) -> Optional[LLMClient]:
        """The configured LLM client, or None when no provider is set or it can't be built."""
        if self._client is not None:
            return self._client
        # Re-read provider settings when a long-lived engine starts a new check.
        cfg = self.config().llm
        if cfg.provider:
            try:
                return get_client(cfg)
            except ValueError:
                pass
        return None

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
        if use_llm and (client := self.client()) is not None:
            ds.append(LlmDiscoverer(client, self.config()))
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

    def _blob(self, view: str, stored: Optional[str] = None) -> Optional[str]:
        data = self._read_view(view)
        if data is None:
            return None
        data = normalise(data)
        if stored and git.matches_blob(data, stored):
            return stored
        return git.hash_bytes(self.root, data)

    def _check_sources(self, check: Check) -> Iterable[tuple[str, Path, str]]:
        """Resolve direct Python scripts and explicit unittest targets without importing code."""
        script = _check_file(check)
        if script:
            if script.endswith(".py") and not Path(script).is_absolute() and ".." not in Path(script).parts:
                yield script, self.root / script, ""
            return
        args = shlex.split(check.spec, posix=os.name != "nt")
        if "-m" not in args:
            return
        module = args.index("-m") + 1
        if args[module:module + 1] != ["unittest"] or "discover" in args[module + 1:]:
            return
        for target in args[module + 1:]:
            parts = target.split(".")
            if not all(part.isidentifier() for part in parts):
                continue
            for i in range(len(parts), 0, -1):
                path = self.root.joinpath(*parts[:i]).with_suffix(".py")
                if path.is_file() or i == 1:
                    yield "unittest:" + target, path, ".".join(parts[i:])
                    break

    def _track_check_scripts(self, index: Index, graph: Graph) -> None:
        """Changes to a shared verifier invalidate each corresponding verdict."""
        current: dict[str, str] = {}
        for edge in graph.edges:
            if edge.check.type is not CheckType.EXECUTABLE:
                continue
            for key, path, symbol in self._check_sources(edge.check):
                if key not in current:
                    current[key] = "missing"
                    if path.is_file() and path.resolve().is_relative_to(self.root):
                        data = path.read_bytes()
                        if symbol:
                            lines = _text_lines(data)
                            span = find_symbol("\n".join(lines), symbol)
                            if span:
                                data = _slice(lines, span).encode("utf-8")
                        current[key] = hashlib.sha256(data).hexdigest()
                if key in index.script_hashes and current[key] != index.script_hashes[key]:
                    edge.state = EdgeState.STALE
        index.script_hashes = current

    # -- check ----------------------------------------------------------------
    def check_staged(self, *, refresh_judgments: bool = False) -> RunResult:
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
            head_graph = base.store.load_graph()
            previous = _definitions(head_graph)
            index = base.store.load_index()
            # Fingerprint the verifier at HEAD, even if it was already checked
            # in the worktree. Local unversioned scripts have no HEAD version.
            base._track_check_scripts(index, head_graph if had_store else self.store.load_graph())
            if not had_store:
                index.script_hashes = {k: v for k, v in index.script_hashes.items() if k.startswith("unittest:")}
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
            local_graph = not had_store and not staged.store.exists()
            if local_graph:
                # Support a deliberately local, entirely unversioned .relcheck/.
                self._require_init()
                self._copy_store(real, staged.store.dir)
            if not staged.store.graph_path.is_file():
                raise EngineError("missing staged .relcheck/graph.json; stage the graph and its checks")
            staged_index = staged.store.load_index()
            staged.store.save_index(index)
            # Endpoint diffs alone miss new or amended contracts. Include both sides
            # of renames so removing a script cannot silently disable its check.
            changed = set(git._run(self.root, [
                "diff", "--cached", "--name-only", "--no-renames", "-z",
            ]).decode("utf-8", "surrogateescape").split("\0"))
            graph = staged.store.load_graph()
            # Local verification clears registration anchors. For newly staged
            # ranges the accompanying index now describes their coordinates.
            # Keep HEAD as the trigger baseline for existing definitions.
            coordinates = {v: b for f in staged_index.files for v, b in f.baselines.items()}
            head_blobs = {v: b for f in index.files for v, b in f.baselines.items()}
            for section in graph.sections:
                original = head_graph.section(section.id)
                if original and (original.file, original.lines) == (section.file, section.lines):
                    continue
                if not section.anchor_blob and coordinates.get(section.file) != head_blobs.get(section.file):
                    section.anchor_blob = coordinates.get(section.file)
                if local_graph and section.anchor_blob and section.file in changed:
                    for edge in graph.edges_of(section.id):
                        edge.state = EdgeState.STALE
            # A registration snapshot can predate subsequent staged edits.
            # Only transfer immutable blobs, never worktree files.
            anchors = {s.anchor_blob for s in graph.sections if s.anchor_blob}
            if anchors:
                copies = {oid: git.hash_bytes(scratch, git.read_blob(self.root, oid))
                          for oid in git.existing_blobs(self.root, anchors)}
                for section in graph.sections:
                    if section.anchor_blob in copies:
                        section.anchor_blob = copies[section.anchor_blob]
            current = _definitions(graph)
            for edge in graph.edges:
                amended = not local_graph and previous.get(edge.id) != current[edge.id]
                if not has_head or amended or _check_file(edge.check) in changed:
                    edge.state = EdgeState.STALE
            staged.store.save_graph(graph)
            staged._judge_cache = self._judge_cache
            run = staged.check(refresh_judgments=refresh_judgments)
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

    def check(self, *, refresh_judgments: bool = False, select: Optional[set[str]] = None,
              force: bool = False, reviews: Iterable[Optional[str]] = ()) -> RunResult:
        """Run incremental checks, all checks (force), or only the requested IDs.

        Even a targeted run advances every baseline. Keep other affected edges
        stale for the next incremental run so no edits go unnoticed. Explicit
        reviews are additive. They never replace a pending check or fake a change.
        """
        self._require_init()
        index = self.store.load_index()
        graph = self.store.load_graph()
        requested = set()
        if reviews:
            if select is not None:
                raise EngineError("review requests require an incremental check")
            available = {e.id for e in graph.edges if e.check.type is CheckType.REVIEW}
            for name in reviews:
                if name is None:
                    if len(available) != 1:
                        raise EngineError("specify --review graph:ID from relcheck list "
                                          f"({len(available)} review relations)")
                    requested.update(available)
                else:
                    key = name.removeprefix("graph:")
                    if key not in available:
                        raise EngineError(f"{name!r} is not a saved graph review")
                    requested.add(key)
        if select is not None:
            missing = select - {e.id for e in graph.edges}
            if missing:
                raise EngineError(f"no edge {sorted(missing)[0]}")
        config = self.config()
        run = RunResult(graph=graph)
        run.notes += self._refresh_index(index, set_missing_baselines=False)
        self._track_check_scripts(index, graph)

        # 1. Advance every baseline. Only graph sections need their old text.
        referenced = {s.file for s in graph.sections}
        show_locations = select is None and not force
        omitted = 0
        old_lines: dict[str, list[str]] = {}
        new_lines: dict[str, list[str]] = {}
        diffs: list[FileDiff] = []
        new_views: list[str] = []
        # Unreferenced baseline blobs may have been pruned or never cloned.
        # Only reuse fingerprints backed by real objects in this repository.
        stored = git.existing_blobs(self.root, (
            blob for f in index.files for blob in f.baselines.values() if blob
        ))
        for f in index.files:
            views = list(dict.fromkeys([*f.baselines, *f.views]))
            for v in views:
                old = f.baselines.get(v)
                new = self._blob(v, old if old in stored else None) if v in f.views else None
                if old is None and new is not None:
                    f.baselines[v] = new          # newly tracked view: nothing to compare yet
                    new_views.append(v)
                    continue
                if old != new:
                    # Unreferenced views need hunks only for the bounded CLI preview.
                    # Endpoints and watches are always diffed, regardless of order.
                    if v in referenced or (show_locations and len(diffs) < LOCATION_LIMIT):
                        d = git.diff_blobs(self.root, old, new, v)
                        if d.hunks or d.binary_changed:
                            diffs.append(d)
                    else:
                        omitted += 1
                    if v in referenced:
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
        changes = diffmod.map_changes((s for s in live if not s.anchor_blob), diffs)
        # A new range already includes edits made before registration. Other
        # sections in the same file still need the full diff from the last check.
        anchored = {s.id: s.anchor_blob for s in live if s.anchor_blob}
        registrations: dict[str, list[str]] = {}
        for s in live:
            if not s.anchor_blob:
                continue
            anchor = s.anchor_blob
            current = next((f.baselines[s.file] for f in index.files if s.file in f.baselines), None)
            if anchor == current:
                old_text[s.id] = _slice(cur_lines(s.file), s.lines)
                changes.append(diffmod.map_section(s, None))
            else:
                if not git.existing_blobs(self.root, [anchor]):
                    raise EngineError(f"registration snapshot unavailable for {s.file}; "
                                      "update the endpoint to its current range")
                lines = registrations.get(anchor)
                if lines is None:
                    lines = _text_lines(git.read_blob(self.root, anchor))
                    if (show_locations and s.symbol and s.file.endswith(".py")
                            and sum(map(len, lines)) + len(lines) <= 262144):
                        registrations[anchor] = lines
                old_text[s.id] = _slice(lines, s.lines)
                changes.append(diffmod.map_section(s, git.diff_blobs(self.root, anchor, current, s.file)))
            s.anchor_blob = None
        diffmod.apply_changes(graph, changes)
        acted = {c.section_id: c.action for c in changes}

        # 3. repair orphans: code, then LLM, else a human
        orphan_notes: dict[str, tuple[str, str]] = {}
        threshold = config.llm.confidence_threshold
        client = self.client()
        llm_repairer = LLMRepairer(client=client) if client else None
        for s in graph.sections:
            if acted.get(s.id) is not Action.DELETED:
                continue
            edges = graph.edges_of(s.id)
            if not edges:
                continue
            edge = edges[0]
            repairer = llm_repairer if any(x.check.type is not CheckType.REVIEW for x in edges) else None
            outcome = attempt_repair(self.root, s, edge, old_text[s.id], CodeRepairer(),
                                     repairer, threshold)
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
        # Diff mapping deliberately includes adjacent lines. A review is only
        # useful when the actual text changed, not when a neighbor was edited.
        review_ids = {sid for e in graph.edges if e.check.type is CheckType.REVIEW
                      for sid in e.section_ids}
        binary_views = {d.path for d in diffs if d.binary_changed}
        # An insertion immediately after the last line can extend a diff range
        # into the next function. Prefer the actual symbol boundary when known.
        for s in graph.sections:
            if (s.id in review_ids and s.id in fired_now and s.change is Action.EDITED
                    and s.symbol and s.file.endswith(".py") and s.file not in binary_views):
                try:
                    span = find_symbol("\n".join(cur_lines(s.file)), s.symbol)
                except (ValueError, RecursionError):
                    span = None
                if span:
                    s.lines = span
        review_changes = {
            s.id for s in graph.sections if s.id in review_ids and s.id in fired_now
            and (s.change is Action.DELETED or s.file in binary_views
                 or old_text.get(s.id) != _slice(cur_lines(s.file), s.lines))
        }
        for e in graph.edges:
            triggers = review_changes if e.check.type is CheckType.REVIEW else fired_now
            if not triggers.isdisjoint(e.section_ids):
                run.section_triggers.add(e.id)
                e.state = EdgeState.STALE

        # 5. run checks
        runners: dict[CheckType, CheckRunner] = {
            CheckType.STATIC: StaticRunner(),
            CheckType.EXECUTABLE: ExecutableRunner(),
            CheckType.LLM: LLMJudgeRunner(client, cache=self._judge_cache, refresh=refresh_judgments),
        }
        for e in graph.edges:
            if select is not None:
                if e.id not in select:
                    continue
            elif not force and e.state is not EdgeState.STALE and e.id not in requested:
                continue
            if e.check.type is CheckType.REVIEW:
                r = review(e, graph, review_changes)
            else:
                r = self._run_edge(e, graph, runners, config, old_text, cur_lines, orphan_notes)
            if r.status is Status.FAIL and not e.check.blocking:
                r.status = Status.WARN
            e.state = EdgeState.SYNCED if r.status in (Status.PASS, Status.WARN) else EdgeState.STALE
            run.results.append(r)

        # 6. save and report
        if show_locations and review_ids and (old_lines or registrations):
            run.notes.extend(review_path_notes(
                graph, old_lines, cur_lines, triggered=run.section_triggers,
                shown={r.edge_id for r in run.results}, limit=LOCATION_LIMIT,
                changed=review_changes, anchored=anchored, registrations=registrations))
        # A requested question alone says nothing about the rest of the diff.
        if (show_locations and not run.section_triggers
                and all(r.edge_id in requested for r in run.results)):
            run.notes.extend(untriggered_changes(diffs, new_views, omitted))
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
        watched = [graph.section(sid) for sid in e.watch]
        if src is None or dst is None or None in watched:
            return Result(e.id, Status.ERROR, "edge points to a missing section", check=e.check.spec)
        orphans = [s for s in (src, dst, *watched) if s.change is Action.DELETED]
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
        if s.id in e.watch:
            repair = f"relcheck update graph:{e.id} --watch {s.file}:<start>-<end> [--watch ...]"
        else:
            repair = f"relcheck relink {e.id} --{'from' if s.id == e.from_ else 'to'} {s.file}:<start>-<end>"
        return Result(
            e.id, Status.NEEDS_HUMAN,
            f"Orphan: {s.file} lines {_fmt_range(s.lines)} was deleted or rewritten",
            check=e.check.spec,
            hint=f"code repair: {code_note}; LLM repair: {llm_note}",
            evidence={"section": s.id, "code_repair": code_note, "llm_repair": llm_note,
                      "resolve": [repair, f"relcheck unlink {e.id}"]})

    # -- graph edits ----------------------------------------------------------
    def resolve_ref(self, ref: str, index: Optional[Index] = None) -> tuple[str, tuple[int, int], Optional[str]]:
        """`path:10-18`, `path:10`, `path::symbol` or `path` -> (view, lines, symbol).

        `path` may be a tracked file or one of its view files. A whole-file ref covers
        every line of the view (binary: line 1).
        """
        view, lines, symbol, _ = self._read_ref(ref, index or self.store.load_index())
        return view, lines, symbol

    def _read_ref(self, ref: str, index: Index) -> tuple[str, tuple[int, int], Optional[str], bytes]:
        """Keep the bytes used for locating a section and fingerprinting it identical."""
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
        path = Path(path.replace("\\", "/")).as_posix()
        if Path(path).is_absolute() or ".." in Path(path).parts:
            raise EngineError("endpoints must be relative to the repository root")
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
        return view, lines, symbol, data

    def _view_for(self, path: str, index: Index) -> str:
        for f in index.files:
            if path in f.views:
                return path
        f = index.get(path)
        if f is None or not f.views:
            p = self.root / path
            if not p.is_file():
                raise EngineError(f"{path} does not exist")
            adapter = adapter_for(path)
            if adapter is None:
                raise EngineError(f"unsupported file type for {path}; use a supported source file")
            if p.is_symlink() or path not in self._candidate_paths():
                raise EngineError(f"{path} is ignored, internal or outside the supported project files")
            # Files introduced after init can be registered immediately. Do not
            # refresh other baselines or enable discovery, hooks or model calls.
            if not isinstance(adapter, TextAdapter):
                raise EngineError(f"run `relcheck init --no-hook --no-discover --no-llm` "
                                  f"to build the views for {path}")
            built = self._build(path, adapter)
            if f is None:
                index.files.append(built)
                f = built
            else:
                f.views = built.views
        if len(f.views) == 1:
            return f.views[0]
        main = [v for v in f.views if v.endswith(("word/document.xml", "content.xml"))]
        if len(main) == 1:
            return main[0]
        raise EngineError(f"{path} has several views; name one of: " + ", ".join(f.views))

    def _registration_ref(self, ref: str, index: Index) -> tuple[str, tuple[int, int], Optional[str], Optional[str]]:
        view, lines, symbol, raw = self._read_ref(ref, index)
        # The new range is already in current coordinates. Advancing the
        # file's shared baseline here could hide edits to older relationships.
        tracked = next(f for f in index.files if view in f.views)
        baseline = tracked.baselines.get(view)
        data = normalise(raw)
        anchor = None
        if baseline is None:
            tracked.baselines[view] = git.hash_bytes(self.root, data)
        elif not git.matches_blob(data, baseline):
            anchor = git.hash_bytes(self.root, data)
        return view, lines, symbol, anchor

    def _section(self, graph: Graph, view: str, lines: tuple[int, int], symbol: Optional[str],
                 anchor: Optional[str]) -> Section:
        for s in graph.sections:
            if (s.file == view and s.lines == lines and s.anchor_blob == anchor
                    and s.change is not Action.DELETED):
                return s
        s = Section(graph.new_id("s"), view, lines, symbol, anchor_blob=anchor)
        graph.sections.append(s)
        return s

    def _validate_check(self, check: Check) -> None:
        if not isinstance(check.spec, str) or not check.spec.strip() or "\0" in check.spec:
            raise EngineError("a check needs a nonempty spec")
        spec = check.spec.strip()
        if check.type is CheckType.STATIC:
            if spec == "exists":
                return
            path = spec.partition(":")[2]
            if (not spec.startswith("exists:") or not path.strip()
                    or Path(path).is_absolute() or ".." in Path(path).parts):
                raise EngineError("a static check needs exists or exists:<relative path>")
        if check.type is CheckType.EXECUTABLE:
            script = _check_file(check)
            if script and script.endswith(".py") and not (self.root / script).is_file():
                raise EngineError(f"check script {script} does not exist")

    def _set_watch(self, edge: Edge, refs: Iterable[str], index: Index, graph: Graph) -> None:
        if isinstance(refs, str):
            raise EngineError("watch must be a list of section references")
        edge.watch = []
        for ref in refs:
            if edge.check.type not in (CheckType.EXECUTABLE, CheckType.REVIEW):
                raise EngineError("--watch on a graph requires an executable or review check")
            section = self._section(graph, *self._registration_ref(str(ref), index))
            if section.id not in edge.section_ids:
                edge.watch.append(section.id)

    def link(self, frm: str, to: str, kind: str, check_type: Optional[str] = None,
             spec: Optional[str] = None,
             blocking: bool = True, source: str = "agent", *, pending: bool = False,
             watch: Iterable[str] = ()) -> Edge:
        self._require_init()
        index, graph = self.store.load_index(), self.store.load_graph()
        try:
            k = Kind(kind)
        except ValueError:
            raise EngineError(f"unknown kind {kind!r}; one of: " + ", ".join(x.value for x in Kind))
        first = self._registration_ref(frm, index)
        second = self._registration_ref(to, index)
        ctype = CheckType(check_type) if check_type else (
            CheckType.EXECUTABLE if spec else CheckType.LLM)
        if spec is None:
            if ctype is CheckType.REVIEW:
                raise EngineError("a review needs a design assumption or question")
            if ctype is CheckType.EXECUTABLE:
                raise EngineError("an executable check needs a command")
            spec = ("exists" if ctype is CheckType.STATIC else
                    f"Both sections must stay consistent ({k.value} relationship).")
        check = Check(ctype, spec, blocking and ctype is not CheckType.REVIEW)
        self._validate_check(check)
        s1 = self._section(graph, *first)
        s2 = self._section(graph, *second)
        if s1.id == s2.id:
            raise EngineError("an edge needs two different sections")
        e = Edge(graph.new_id("e"), s1.id, s2.id, k, Source(source), check)
        self._set_watch(e, watch, index, graph)
        if pending and ctype is not CheckType.REVIEW:
            e.state = EdgeState.STALE
        graph.edges.append(e)
        self.store.save_index(index)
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
        used = {sid for x in graph.edges for sid in x.section_ids}
        graph.sections = [s for s in graph.sections if s.id in used]
        self.store.save_graph(graph)
        self._log(f"unlink {edge_id}")
        return e

    def relink(self, edge_id: str, frm: Optional[str] = None, to: Optional[str] = None,
               *, spec: Optional[str] = None, watch: Optional[Iterable[str]] = None) -> Edge:
        """Update endpoints or the check in place and trigger the next check."""
        self._require_init()
        if not frm and not to and spec is None and watch is None:
            raise EngineError("update needs an endpoint, check or watch change")
        index, graph = self.store.load_index(), self.store.load_graph()
        e = next((x for x in graph.edges if x.id == edge_id), None)
        if e is None:
            raise EngineError(f"no edge {edge_id}")
        if spec is not None:
            e.check.spec = spec
            self._validate_check(e.check)
        for ref, attr in ((frm, "from_"), (to, "to")):
            if not ref:
                continue
            view, lines, symbol, anchor = self._registration_ref(ref, index)
            old = graph.section(getattr(e, attr))
            others = [x for x in graph.edges if x is not e and getattr(old, "id", None) in x.section_ids]
            if old is not None and not others:
                old.file, old.lines, old.symbol, old.change = view, lines, symbol, Action.EDITED
                old.anchor_blob = anchor
            else:
                setattr(e, attr, self._section(graph, view, lines, symbol, anchor).id)
        left, right = graph.section(e.from_), graph.section(e.to)
        if left and right and (left.file, left.lines) == (right.file, right.lines):
            raise EngineError("an edge needs two different sections")
        if watch is not None:
            self._set_watch(e, watch, index, graph)
        else:
            e.watch = [sid for sid in e.watch if sid not in (e.from_, e.to)]
        e.state = EdgeState.STALE
        used = {sid for x in graph.edges for sid in x.section_ids}
        graph.sections = [s for s in graph.sections if s.id in used]
        self.store.save_index(index)
        self.store.save_graph(graph)
        self._log(f"relink {edge_id} from={frm or '-'} to={to or '-'}"
                  + (" check=updated" if spec is not None else ""))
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
