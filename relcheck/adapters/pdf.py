"""PDF adapter: text is extracted per page into the mirror, one paragraph per line.

Needs the optional `pypdf` dependency (`pip install "relcheck[pdf]"`).
The view has a `## Page N` heading before each page, so page numbers appear in the
view and an edge can point at a page's paragraphs.
"""
from __future__ import annotations

from pathlib import Path

from relcheck.adapters.base import Adapter
from relcheck.model import File


def paragraphs(page_text: str) -> list[str]:
    """Split extracted page text into paragraphs: blank lines separate them, and
    the visual lines inside one paragraph are joined with spaces."""
    out: list[str] = []
    block: list[str] = []
    for raw in page_text.splitlines():
        line = raw.strip()
        if line:
            block.append(line)
        elif block:
            out.append(" ".join(block))
            block = []
    if block:
        out.append(" ".join(block))
    return out


def render_pages(pages: list[str]) -> str:
    """Build the view text: a `## Page N` heading, then one paragraph per line."""
    chunks: list[str] = []
    for number, page_text in enumerate(pages, start=1):
        chunks.append(f"## Page {number}")
        chunks.extend(paragraphs(page_text))
        chunks.append("")
    return "\n".join(chunks).rstrip("\n") + "\n"


class PdfAdapter(Adapter):
    name = "pdf"

    def supports(self, path: str) -> bool:
        return Path(path).suffix.lower() == ".pdf"

    def build_views(self, repo_root: Path, path: str, mirror_dir: Path) -> File:
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise RuntimeError(
                'PDF support needs pypdf: pip install "relcheck[pdf]"') from exc

        reader = PdfReader(str(repo_root / path))
        pages = [page.extract_text() or "" for page in reader.pages]

        view_abs = mirror_dir / path / "text.txt"
        view_abs.parent.mkdir(parents=True, exist_ok=True)
        view_abs.write_bytes(render_pages(pages).encode("utf-8"))
        view = view_abs.relative_to(repo_root).as_posix()
        return File(path=path, adapter=self.name, views=[view], baselines={})
