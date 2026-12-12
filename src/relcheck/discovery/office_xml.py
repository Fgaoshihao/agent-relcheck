"""Office discovery (WP9a): explicit edges from the package XML.

For every part with a `_rels/<part>.rels` file, each line (paragraph/row) of the part that
uses a relationship id (`r:embed`, `r:id`, `r:link`) gets an edge to the relationship's
target: an embedded media/part view of the same package, or a tracked repo file (relative
hyperlink). Kind `resource`, static check "exists:<target view path>".
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath

from relcheck.discovery.base import Collector, Discoverer, read_lines
from relcheck.model import Check, CheckType, File, Kind, Nature, Source

_RID = re.compile(r'\br:(?:embed|id|link|pict)="([^"]+)"')


def _norm(p: PurePosixPath) -> str:
    out: list[str] = []
    for part in p.parts:
        if part == "..":
            if out:
                out.pop()
        elif part != ".":
            out.append(part)
    return "/".join(out)


def parse_rels(text: str) -> dict[str, tuple[str, bool]]:
    """Relationship id -> (target, is_external)."""
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError:
        return {}
    return {r.get("Id", ""): (r.get("Target", ""), r.get("TargetMode") == "External")
            for r in root if r.get("Id") and r.get("Target")}


class OfficeXmlDiscoverer(Discoverer):
    def discover(self, repo_root, files, graph):
        c = Collector(graph)
        tracked = {f.path: f for f in files}
        for f in files:
            if f.adapter != "office":
                continue
            views = set(f.views)
            for rels_view in sorted(v for v in views if v.endswith(".rels")):
                rp = PurePosixPath(rels_view)
                if rp.parent.name != "_rels":
                    continue
                part_dir = rp.parent.parent
                part_view = (part_dir / rp.name[:-len(".rels")]).as_posix()
                if part_view not in views:
                    continue
                rels = parse_rels("\n".join(read_lines(repo_root, rels_view)))
                for lineno, line in enumerate(read_lines(repo_root, part_view), 1):
                    for rid in dict.fromkeys(_RID.findall(line)):
                        if rid not in rels:
                            continue
                        target, external = rels[rid]
                        tview = None
                        if not external:
                            full = _norm(part_dir / target) if not target.startswith("/") else None
                            tview = full if full in views else None
                        else:
                            tf = tracked.get(target.replace("\\", "/").lstrip("./"))
                            tview = tf.views[0] if tf and tf.views else None
                        if tview is None:
                            continue
                        n = max(1, len(read_lines(repo_root, tview)))
                        is_text = tview.endswith((".xml", ".rels", ".txt", ".md"))
                        to = c.section(tview, (1, n if is_text else 1))
                        frm = c.section(part_view, (lineno, lineno))
                        c.edge(frm, to, Kind.RESOURCE, Nature.EXPLICIT, Source.XML,
                               Check(CheckType.STATIC, f"exists:{tview}"))
        return c.sections, c.edges
