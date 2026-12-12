"""Office adapter (WP4): .docx .xlsx .pptx .odt .ods -> normalised XML views in the mirror.

A package is unpacked to `<mirror_dir>/<path>/...`. Every XML part is normalised so a line
diff shows only real changes; media and other non-XML parts are kept byte for byte. Each
extracted part is one view file.
"""
from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path, PurePosixPath

from relcheck.adapters.base import Adapter
from relcheck.model import File

EXTENSIONS = (".docx", ".xlsx", ".pptx", ".odt", ".ods")
_XML_SUFFIXES = (".xml", ".rels", ".vml")

# Attributes that change on every save and carry no meaning for relationships.
_VOLATILE_ATTR = re.compile(
    r'\s+(?:w:rsid\w*|w14:paraId|w14:textId|w:rsidR\w*)="[^"]*"'
)
# Elements that start a new line: paragraphs, headings, spreadsheet rows, table rows.
_BLOCK_TAGS = r"(?:w:p|a:p|text:p|text:h|row|table:table-row|table:table|w:tbl|w:tr)"
_BLOCK_OPEN = re.compile(r"<(?=%s[\s>/])" % _BLOCK_TAGS)
_BLOCK_CLOSE = re.compile(r"(</%s>)" % _BLOCK_TAGS)
# Pretty-printing whitespace between tags (only whitespace containing a newline;
# a bare " " inside <w:t> is content and must stay).
_INDENT = re.compile(r">\s*\n\s*<")
# <w:r>[<w:rPr>..</w:rPr>]<w:t ...>text</w:t></w:r> (and a:r / a:rPr / a:t for pptx)
_RUN = re.compile(
    r"<(?P<p>[wa]):r>(?P<props><(?P=p):rPr>(?:(?!</(?P=p):rPr>).)*</(?P=p):rPr>|<(?P=p):rPr/>)?"
    r"<(?P=p):t(?P<attrs>(?:\s[^>]*)?)>(?P<text>[^<]*)</(?P=p):t></(?P=p):r>",
    re.S,
)


def _merge_runs(xml: str) -> str:
    """Merge adjacent text runs that have identical formatting."""
    out: list[str] = []
    pos = 0
    prev = None  # (prefix, props, text-so-far) of the run just emitted
    for m in _RUN.finditer(xml):
        gap = xml[pos:m.start()]
        props = m.group("props") or ""
        if prev is not None and gap == "" and prev[0] == m.group("p") and prev[1] == props:
            prev[2].append(m.group("text"))
        else:
            if prev is not None:
                out.append(_emit(prev))
            out.append(gap)
            prev = (m.group("p"), props, [m.group("text")])
        pos = m.end()
    if prev is not None:
        out.append(_emit(prev))
    out.append(xml[pos:])
    return "".join(out)


def _emit(prev: tuple[str, str, list[str]]) -> str:
    p, props, texts = prev
    text = "".join(texts)
    space = ' xml:space="preserve"' if text != text.strip() else ""
    return f"<{p}:r>{props}<{p}:t{space}>{text}</{p}:t></{p}:r>"


def normalise_xml(data: bytes) -> bytes:
    """Return `data` as UTF-8, LF, one paragraph/row per line, without save-volatile ids."""
    text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    text = _VOLATILE_ATTR.sub("", text)
    text = _INDENT.sub("><", text)
    text = _merge_runs(text)
    text = _BLOCK_OPEN.sub("\n<", text)
    text = _BLOCK_CLOSE.sub(r"\1\n", text)
    # Declaration on its own line; drop blank lines.
    text = re.sub(r"(\?>)\s*<", r"\1\n<", text, count=1)
    lines = [ln for ln in text.split("\n") if ln.strip()]
    return ("\n".join(lines) + "\n").encode("utf-8")


class OfficeAdapter(Adapter):
    name = "office"

    def supports(self, path: str) -> bool:
        return path.lower().endswith(EXTENSIONS)

    def build_views(self, repo_root: Path, path: str, mirror_dir: Path) -> File:
        """`mirror_dir` is the mirror root (`.relcheck/mirror`); parts go to `<mirror_dir>/<path>/`."""
        repo_root = Path(repo_root)
        target = Path(mirror_dir) / path
        if target.exists():
            shutil.rmtree(target)  # drop parts removed since the last build
        target.mkdir(parents=True)
        views: list[str] = []
        with zipfile.ZipFile(repo_root / path) as zf:
            for info in sorted(zf.infolist(), key=lambda i: i.filename):
                if info.is_dir():
                    continue
                rel = PurePosixPath(info.filename)
                if rel.is_absolute() or ".." in rel.parts:
                    continue  # refuse zip-slip entries
                out = target.joinpath(*rel.parts)
                out.parent.mkdir(parents=True, exist_ok=True)
                data = zf.read(info)
                if rel.name.lower().endswith(_XML_SUFFIXES):
                    data = normalise_xml(data)
                out.write_bytes(data)
                views.append(out.relative_to(repo_root).as_posix())
        return File(path=path, adapter=self.name, views=views)
