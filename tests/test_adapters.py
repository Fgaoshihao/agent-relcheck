from pathlib import Path

import pytest

from relcheck.adapters.binary import BinaryAdapter
from relcheck.adapters.markup import MarkupAdapter, is_minified, pretty_print
from relcheck.adapters.pdf import PdfAdapter, paragraphs, render_pages
from relcheck.adapters.text import TextAdapter


def test_text_supports_and_reads_in_place(tmp_path: Path):
    (tmp_path / "pdf_pages.py").write_text("def read_page(pdf, n):\n    return n\n")
    a = TextAdapter()
    assert a.supports("pdf_pages.py") and a.supports("docs/README.md")
    assert not a.supports("image.png")
    f = a.build_views(tmp_path, "pdf_pages.py", tmp_path / ".relcheck" / "mirror")
    assert f.adapter == "text" and f.views == ["pdf_pages.py"] and f.baselines == {}
    assert not (tmp_path / ".relcheck").exists()  # no copy made


def test_markup_formatted_file_read_in_place(tmp_path: Path):
    (tmp_path / "page.html").write_text("<html>\n<body>\n<p>Hi</p>\n</body>\n</html>\n")
    f = MarkupAdapter().build_views(tmp_path, "page.html", tmp_path / ".relcheck/mirror")
    assert f.views == ["page.html"]


def test_markup_minified_gets_pretty_view(tmp_path: Path):
    text = "<html><body>" + "<p>x</p>" * 60 + "</body></html>"
    (tmp_path / "min.svg").write_text(text)
    f = MarkupAdapter().build_views(tmp_path, "min.svg", tmp_path / ".relcheck/mirror")
    assert f.views == [".relcheck/mirror/min.svg/view.svg"]
    view = (tmp_path / f.views[0]).read_text(encoding="utf-8")
    lines = view.splitlines()
    assert lines[0] == "<html>" and lines[1] == "<body>" and lines[2] == "<p>x</p>"
    assert view.endswith("\n")


def test_markup_detection_and_pretty_print():
    assert is_minified("a" * 201) and not is_minified("short\nlines")
    assert pretty_print("<a><b>t</b></a>") == "<a>\n<b>t</b>\n</a>\n"


def test_binary_is_single_section(tmp_path: Path):
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\x00\x01")
    a = BinaryAdapter()
    assert a.supports("logo.png") and not a.supports("notes.md")
    f = a.build_views(tmp_path, "logo.png", tmp_path / ".relcheck/mirror")
    assert f.adapter == "binary" and f.views == ["logo.png"]


def test_paragraphs_join_visual_lines():
    assert paragraphs("one two\nthree\n\n\nfour\n") == ["one two three", "four"]


def test_render_pages_has_page_headings():
    out = render_pages(["Intro line\nmore", "Second page"])
    assert out == "## Page 1\nIntro line more\n\n## Page 2\nSecond page\n"


def _minimal_pdf(pages: list[str]) -> bytes:
    """Hand-built PDF with one Helvetica text line per page (with a valid xref table)."""
    objs: list[bytes] = []
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(pages)))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    font_ref = 3 + 2 * len(pages)
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 800] "
            f"/Contents {4 + 2 * i} 0 R /Resources << /Font << /F1 {font_ref} 0 R >> >> >>"
            .encode())
        objs.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_at}\n%%EOF\n").encode()
    return bytes(out)


def test_pdf_view_per_page(tmp_path: Path):
    pytest.importorskip("pypdf")
    (tmp_path / "doc.pdf").write_bytes(_minimal_pdf(["First page text", "Second page text"]))
    f = PdfAdapter().build_views(tmp_path, "doc.pdf", tmp_path / ".relcheck/mirror")
    assert f.adapter == "pdf" and f.views == [".relcheck/mirror/doc.pdf/text.txt"]
    view = (tmp_path / f.views[0]).read_text(encoding="utf-8")
    assert view.splitlines()[0] == "## Page 1"
    assert "First page text" in view and "## Page 2" in view and "Second page text" in view
    assert PdfAdapter().supports("doc.PDF") and not PdfAdapter().supports("doc.docx")
