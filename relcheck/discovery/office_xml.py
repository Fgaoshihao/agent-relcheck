"""Office discovery: edges from an Office file to OTHER files in the repo, without an LLM.

Links inside one package (paragraph -> embedded image) are the Office program's business and
are not tracked. Cross-file links are found in:
* `_rels/*.rels` relationships with `TargetMode="External"` (linked images and media,
  hyperlinks to project files, linked OLE objects and charts, Excel `externalLinks`);
* Word fields `INCLUDETEXT`, `INCLUDEPICTURE` (and `LINK`) in the document part.

Only targets that resolve to a tracked file become edges. Each edge goes from the line of the
part that uses the link to the target file, and is checked by the LLM judge (needs a person
when no LLM is configured).
"""
from __future__ import annotations

import html
import re
from pathlib import PurePosixPath
from urllib.parse import unquote

from relcheck.discovery.base import Collector, Discoverer, read_lines
from relcheck.model import Check, CheckType, File, Kind, Source
from relcheck.adapters.office import EXTENSIONS

import xml.etree.ElementTree as ET

_RID = re.compile(r'\br:(?:embed|id|link|pict)="([^"]+)"')
_INSTR_TEXT = re.compile(r"<w:instrText[^>]*>(.*?)</w:instrText>", re.S)
_INSTR_ATTR = re.compile(r'\bw:instr="([^"]*)"')
_FIELD = re.compile(r'\b(INCLUDETEXT|INCLUDEPICTURE|LINK)\s+(?:"((?:[^"\\]|\\.)*)"|(\S+))', re.I)
_TEXT_SUFFIXES = (".md", ".txt", ".rst", ".html", ".htm", ".py", ".json", ".csv", ".toml",
                  ".yaml", ".yml", ".xml", ".rels", ".tex", ".js", ".ts", ".c", ".h", ".java")


def parse_rels(text: str) -> dict[str, tuple[str, bool]]:
    """Relationship id -> (target, is_external)."""
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError:
        return {}
    return {r.get("Id", ""): (r.get("Target", ""), r.get("TargetMode") == "External")
            for r in root if r.get("Id") and r.get("Target")}


def _resolve(target: str, office_path: str, tracked: dict[str, File]) -> File | None:
    """Map a link target to a tracked repo file, or None (web URLs, missing files, other repos)."""
    t = html.unescape(target).strip()
    low = t.lower()
    if low.startswith("file://"):
        t = t[len("file://"):]
        if re.match(r"/[A-Za-z]:", t):
            t = t[1:]
    elif re.match(r"[a-z][a-z0-9+.-]*:(?!\\|/)", low):  # http:, mailto:, ... but not C:\
        return None
    t = unquote(t).replace("\\\\", "/").replace("\\", "/").split("#")[0]
    if not t:
        return None
    base = PurePosixPath(office_path).parent
    parts: list[str] = []
    for part in (base / t).parts if not t.startswith("/") else PurePosixPath(t).parts[1:]:
        if part == "..":
            if parts:
                parts.pop()
        elif part not in (".", ""):
            parts.append(part)
    cand = "/".join(parts)
    if cand in tracked:
        return tracked[cand]
    # absolute Windows/Unix paths from the author's machine: accept only an unambiguous
    # suffix match inside the repo (e.g. C:/Users/me/proj/data/x.xlsx -> data/x.xlsx)
    norm = t.replace("\\", "/").lstrip("/")
    hits = [f for p, f in tracked.items() if norm == p or norm.endswith("/" + p)]
    return hits[0] if len(hits) == 1 else None


def _field_targets(line: str) -> list[str]:
    texts = [html.unescape(m) for m in _INSTR_TEXT.findall(line)]
    instr = "".join(texts)
    out = [m.group(2) if m.group(2) is not None else m.group(3) for m in _FIELD.finditer(instr)]
    for attr in _INSTR_ATTR.findall(line):
        out += [m.group(2) if m.group(2) is not None else m.group(3)
                for m in _FIELD.finditer(html.unescape(attr))]
    return out


class OfficeXmlDiscoverer(Discoverer):
    def discover(self, repo_root, files, graph):
        c = Collector(graph)
        tracked = {f.path: f for f in files}
        for f in files:
            if f.adapter != "office" or not f.path.lower().endswith(EXTENSIONS):
                continue
            views = set(f.views)

            def link(part_view: str, lineno: int, target_file: File) -> None:
                if target_file.path == f.path or not target_file.views:
                    return
                tview = target_file.views[0]
                n = max(1, len(read_lines(repo_root, tview)))
                to = c.section(tview, (1, n if tview.lower().endswith(_TEXT_SUFFIXES) else 1))
                frm = c.section(part_view, (lineno, lineno))
                rubric = (f"{f.path} links to {target_file.path}. After a change to either file, "
                          "does what the Office file says about the linked file still match it?")
                c.edge(frm, to, Kind.RESOURCE, Source.XML, Check(CheckType.LLM, rubric))

            # 1. external relationships
            for rels_view in sorted(v for v in views if v.endswith(".rels")):
                rp = PurePosixPath(rels_view)
                if rp.parent.name != "_rels":
                    continue
                part_view = (rp.parent.parent / rp.name[:-len(".rels")]).as_posix()
                if part_view not in views:
                    continue
                rels = parse_rels("\n".join(read_lines(repo_root, rels_view)))
                for lineno, line in enumerate(read_lines(repo_root, part_view), 1):
                    for rid in dict.fromkeys(_RID.findall(line)):
                        target, external = rels.get(rid, ("", False))
                        if not external:
                            continue
                        tf = _resolve(target, f.path, tracked)
                        if tf:
                            link(part_view, lineno, tf)
            # 2. Word fields
            for v in sorted(views):
                if not (v.endswith(".xml") and "/word/" in v):
                    continue
                for lineno, line in enumerate(read_lines(repo_root, v), 1):
                    if "INCLUDE" not in line.upper() and "LINK" not in line.upper():
                        continue
                    for target in dict.fromkeys(_field_targets(line)):
                        tf = _resolve(target, f.path, tracked)
                        if tf:
                            link(v, lineno, tf)
        return c.sections, c.edges
