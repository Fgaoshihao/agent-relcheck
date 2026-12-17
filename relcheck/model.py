"""Shared contract: data model for relcheck. No dependencies on other relcheck modules.

Everything else imports from here. Changing this file changes the contract for all
work packages, so it needs review. All dataclasses serialise to plain dicts
(`to_dict` / `from_dict`) matching the `.relcheck/graph.json` layout in the plan.
Paths are repo-relative, forward slashes. Line ranges are 1-based and inclusive.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Iterable, Optional


class _StrEnum(str, Enum):
    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


class Kind(_StrEnum):
    CODE = "code"
    CONTRACT = "contract"
    RESOURCE = "resource"
    PACKAGING = "packaging"
    CONFIG = "config"
    SCHEMA = "schema"
    TEST = "test"
    GENERATED = "generated"
    DOCS = "docs"
    TRANSLATION = "translation"
    DUPLICATE = "duplicate"


class Source(_StrEnum):
    """Who created an edge."""
    AST = "ast"  # Preserve provenance in older graphs. Discovery no longer emits this.
    XML = "xml"
    LLM = "llm"
    AGENT = "agent"
    HUMAN = "human"


class CheckType(_StrEnum):
    STATIC = "static"
    EXECUTABLE = "executable"
    LLM = "llm"
    REVIEW = "review"  # an assumption for the current agent, no automatic verdict


class Action(_StrEnum):
    """What a diff did to a section."""
    SAME = "same"
    SHIFTED = "shifted"
    EDITED = "edited"
    DELETED = "deleted"  # orphan


class EdgeState(_StrEnum):
    SYNCED = "synced"
    STALE = "stale"


class Status(_StrEnum):
    """Outcome of one check run, and where it is reported.

    Runners report FAIL whenever the check fails. The LLM runner itself turns a failure
    below `llm.confidence_threshold` into WARN. The engine turns FAIL on a check with
    `blocking=False` into WARN.
    """
    PASS = "pass"
    FAIL = "fail"                # agent report; blocks commit (exit 1)
    WARN = "warn"                # human report; does not block
    ERROR = "error"              # check crashed; human report; blocks (exit 2)
    NEEDS_HUMAN = "needs_human"  # unrepairable orphan; human report; blocks (exit 2)


# Exit codes of `relcheck check` / the hook. Both 1 and 2 block the commit.
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NEEDS_HUMAN = 2


# The one place that decides whether NEEDS_HUMAN blocks the commit (exit 2). It covers orphans,
# scripts that exit 3, and LLM-judge edges when no LLM is configured. Set to False to make
# those reports advisory: they still go to the human report, but the exit code stays 0.
# ERROR (a crashed check) always blocks.
NEEDS_HUMAN_BLOCKS = True


def exit_code(statuses: Iterable[Status]) -> int:
    """2 if anything needs a human (ERROR, NEEDS_HUMAN), else 1 if any FAIL, else 0."""
    seen = set(statuses)
    blocking = {Status.ERROR} | ({Status.NEEDS_HUMAN} if NEEDS_HUMAN_BLOCKS else set())
    if seen & blocking:
        return EXIT_NEEDS_HUMAN
    if Status.FAIL in seen:
        return EXIT_FAILED
    return EXIT_OK


@dataclass
class File:
    path: str                      # repo-relative, forward slashes
    adapter: str                   # "text" | "markup" | "office" | "pdf" | "binary"
    views: list[str] = field(default_factory=list)  # view files (repo-relative); text: [path]
    # view path -> git blob hash of its last checked state (one per view: Office files
    # have several XML parts). Empty until the first successful check.
    baselines: dict[str, str] = field(default_factory=dict)


@dataclass
class Index:
    """`.relcheck/index.json`: the manifest of tracked files."""
    files: list[File] = field(default_factory=list)
    script_hashes: dict[str, str] = field(default_factory=dict)  # direct graph check scripts

    def get(self, path: str) -> Optional[File]:
        return next((f for f in self.files if f.path == path), None)


@dataclass
class Section:
    id: str
    file: str                      # view file path (repo-relative)
    lines: tuple[int, int]         # 1-based inclusive; binary files use (1, 1)
    symbol: Optional[str] = None   # e.g. "pdf_pages::read_page"
    change: Action = Action.SAME   # set by the last diff
    # A section registered after edits uses the text at registration until the next diff.
    anchor_blob: Optional[str] = None


@dataclass
class Check:
    type: CheckType
    spec: str                      # static target, command, LLM rubric or review question
    blocking: bool = True


@dataclass
class Edge:
    id: str
    from_: str                     # section id (JSON key "from")
    to: str                        # section id
    kind: Kind
    source: Source
    check: Check
    state: EdgeState = EdgeState.SYNCED
    watch: list[str] = field(default_factory=list)  # additional trigger section IDs

    @property
    def section_ids(self) -> tuple[str, ...]:
        return (self.from_, self.to, *self.watch)


@dataclass
class Result:
    edge_id: str
    status: Status
    message: str = ""
    expected: Optional[str] = None
    actual: Optional[str] = None
    check: str = ""                # command or spec that ran
    hint: str = ""
    confidence: Optional[float] = None  # LLM checks only
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class Hunk:
    """One `git diff -U0` hunk: old_count lines at old_start became new_count at new_start.

    Numbers are exactly as git prints them. A missing count means 1. When a count is 0,
    its start is the line *after which* lines were inserted (or removed), so
    `@@ -10,0 +11,3 @@` inserts 3 lines after old line 10.
    """
    old_start: int
    old_count: int
    new_start: int
    new_count: int


@dataclass
class FileDiff:
    """All hunks of one view file between baseline and now. Produced by git.py (WP1),
    consumed by diff.py (WP2). For binary views `hunks` is empty and `binary_changed`
    says whether the bytes differ."""
    path: str                      # view file path (repo-relative)
    hunks: list[Hunk] = field(default_factory=list)
    binary_changed: bool = False


@dataclass
class SectionChange:
    """diff.py's verdict for one section. `lines` is the new range (None if DELETED)."""
    section_id: str
    action: Action
    lines: Optional[tuple[int, int]] = None


@dataclass
class LLMConfig:
    provider: str = ""             # "deepseek" | "claude" | "openai"
    mode: str = "api"              # "api" | "cli"
    model: str = ""
    confidence_threshold: float = 0.8
    # Any other keys under "llm" (e.g. API key env var, CLI command), kept for WP7.
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class Config:
    llm: LLMConfig = field(default_factory=LLMConfig)


@dataclass
class Graph:
    sections: list[Section] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)

    def section(self, section_id: str) -> Optional[Section]:
        return next((s for s in self.sections if s.id == section_id), None)

    def edges_of(self, section_id: str) -> list[Edge]:
        """Edges triggered by an endpoint or an additional watched section."""
        return [e for e in self.edges if section_id in e.section_ids]

    def new_id(self, prefix: str) -> str:
        """Next free id like "s3" / "e7" (prefix "s" for sections, "e" for edges)."""
        used = {x.id for x in (*self.sections, *self.edges)}
        n = 1
        while f"{prefix}{n}" in used:
            n += 1
        return f"{prefix}{n}"


# --- (de)serialisation -----------------------------------------------------

def _plain(obj: Any) -> Any:
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, dict):
        return {("from" if k == "from_" else k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def to_dict(obj: Any) -> dict[str, Any]:
    """Dataclass -> JSON-ready dict. Edge.from_ is written as "from" at any depth."""
    return _plain(asdict(obj))


def section_from_dict(d: dict[str, Any]) -> Section:
    anchor = d.get("anchor_blob")
    if anchor is not None and not isinstance(anchor, str):
        raise ValueError("invalid registration snapshot")
    return Section(id=d["id"], file=d["file"], lines=(d["lines"][0], d["lines"][1]),
                   symbol=d.get("symbol"), change=Action(d.get("change", "same")),
                   anchor_blob=anchor)


def edge_from_dict(d: dict[str, Any]) -> Edge:
    c = d["check"]
    watch = d.get("watch", [])
    if not isinstance(watch, list) or any(not isinstance(item, str) for item in watch):
        raise ValueError("invalid watch section IDs")
    return Edge(id=d["id"], from_=d["from"], to=d["to"], kind=Kind(d["kind"]),
                source=Source(d["source"]),  # an old "nature" key is ignored
                check=Check(CheckType(c["type"]), c["spec"], c.get("blocking", True)),
                state=EdgeState(d.get("state", "synced")), watch=watch)


def file_from_dict(d: dict[str, Any]) -> File:
    return File(path=d["path"], adapter=d["adapter"], views=list(d.get("views", [])),
                baselines=dict(d.get("baselines", {})))


def index_to_dict(i: Index) -> dict[str, Any]:
    data = {"files": [to_dict(f) for f in i.files]}
    if i.script_hashes:
        data["script_hashes"] = dict(i.script_hashes)
    return data


def index_from_dict(d: dict[str, Any]) -> Index:
    return Index([file_from_dict(f) for f in d.get("files", [])], dict(d.get("script_hashes", {})))


def graph_to_dict(g: Graph) -> dict[str, Any]:
    sections = [to_dict(s) for s in g.sections]
    for section in sections:
        if section["anchor_blob"] is None:
            del section["anchor_blob"]
    edges = [to_dict(e) for e in g.edges]
    for edge in edges:
        if not edge["watch"]:
            del edge["watch"]
    return {"sections": sections, "edges": edges}


def graph_from_dict(d: dict[str, Any]) -> Graph:
    return Graph([section_from_dict(s) for s in d.get("sections", [])],
                 [edge_from_dict(e) for e in d.get("edges", [])])


def config_from_dict(d: dict[str, Any]) -> Config:
    llm = dict(d.get("llm") or {})
    known = {k: llm.pop(k) for k in ("provider", "mode", "model", "confidence_threshold") if k in llm}
    return Config(LLMConfig(known.get("provider", ""), known.get("mode", "api"),
                            known.get("model", ""), float(known.get("confidence_threshold", 0.8)),
                            options=llm))


def config_to_dict(c: Config) -> dict[str, Any]:
    llm = to_dict(c.llm)
    llm.update(llm.pop("options"))
    return {"llm": llm}
