"""Shared contract: data model for relcheck. No dependencies on other relcheck modules.

Everything else imports from here. Changing this file changes the contract for all
work packages, so it needs review. All dataclasses serialise to plain dicts
(`to_dict` / `from_dict`) matching the `.relcheck/graph.json` layout in the plan.
Paths are repo-relative, forward slashes. Line ranges are 1-based and inclusive.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Optional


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


class Nature(_StrEnum):
    EXPLICIT = "explicit"
    IMPLICIT = "implicit"


class Source(_StrEnum):
    """Who created an edge."""
    AST = "ast"
    XML = "xml"
    LLM = "llm"
    AGENT = "agent"
    HUMAN = "human"


class CheckType(_StrEnum):
    STATIC = "static"
    EXECUTABLE = "executable"
    LLM = "llm"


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
    PASS = "pass"
    FAIL = "fail"          # blocks commit (exit 1)
    WARN = "warn"          # e.g. LLM below confidence threshold; does not block
    ERROR = "error"        # check crashed; goes to human report
    NEEDS_HUMAN = "needs_human"  # unrepairable orphan (exit 2)


# Exit codes of `relcheck check` / the hook.
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NEEDS_HUMAN = 2


@dataclass
class File:
    path: str                      # repo-relative, forward slashes
    adapter: str                   # "text" | "markup" | "office" | "pdf" | "binary"
    views: list[str] = field(default_factory=list)  # view files (repo-relative); text: [path]
    baseline: Optional[str] = None  # git blob hash of last checked state


@dataclass
class Section:
    id: str
    file: str                      # view file path (repo-relative)
    lines: tuple[int, int]         # 1-based inclusive; binary files use (1, 1)
    symbol: Optional[str] = None   # e.g. "pdf_pages::read_page"
    change: Action = Action.SAME   # set by the last diff


@dataclass
class Check:
    type: CheckType
    spec: str                      # static: "signature"; executable: command; llm: prompt/rubric
    blocking: bool = True


@dataclass
class Edge:
    id: str
    from_: str                     # section id (JSON key "from")
    to: str                        # section id
    kind: Kind
    nature: Nature
    source: Source
    check: Check
    state: EdgeState = EdgeState.SYNCED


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
    """One `git diff -U0` hunk: old_count lines at old_start became new_count at new_start."""
    old_start: int
    old_count: int
    new_start: int
    new_count: int


@dataclass
class LLMConfig:
    provider: str = ""             # "deepseek" | "claude" | "openai"
    mode: str = "api"              # "api" | "cli"
    model: str = ""
    confidence_threshold: float = 0.8


@dataclass
class Config:
    llm: LLMConfig = field(default_factory=LLMConfig)


@dataclass
class Graph:
    sections: list[Section] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)


# --- (de)serialisation -----------------------------------------------------

def _plain(obj: Any) -> Any:
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def to_dict(obj: Any) -> dict[str, Any]:
    """Dataclass -> JSON-ready dict. Edge.from_ is written as "from"."""
    d = _plain(asdict(obj))
    if "from_" in d:
        d["from"] = d.pop("from_")
    return d


def section_from_dict(d: dict[str, Any]) -> Section:
    return Section(id=d["id"], file=d["file"], lines=(d["lines"][0], d["lines"][1]),
                   symbol=d.get("symbol"), change=Action(d.get("change", "same")))


def edge_from_dict(d: dict[str, Any]) -> Edge:
    c = d["check"]
    return Edge(id=d["id"], from_=d["from"], to=d["to"], kind=Kind(d["kind"]),
                nature=Nature(d["nature"]), source=Source(d["source"]),
                check=Check(CheckType(c["type"]), c["spec"], c.get("blocking", True)),
                state=EdgeState(d.get("state", "synced")))


def file_from_dict(d: dict[str, Any]) -> File:
    return File(path=d["path"], adapter=d["adapter"], views=list(d.get("views", [])),
                baseline=d.get("baseline"))


def graph_to_dict(g: Graph) -> dict[str, Any]:
    return {"sections": [to_dict(s) for s in g.sections], "edges": [to_dict(e) for e in g.edges]}


def graph_from_dict(d: dict[str, Any]) -> Graph:
    return Graph([section_from_dict(s) for s in d.get("sections", [])],
                 [edge_from_dict(e) for e in d.get("edges", [])])


def config_from_dict(d: dict[str, Any]) -> Config:
    l = d.get("llm", {})
    return Config(LLMConfig(l.get("provider", ""), l.get("mode", "api"),
                            l.get("model", ""), float(l.get("confidence_threshold", 0.8))))
