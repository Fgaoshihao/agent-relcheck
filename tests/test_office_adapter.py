import zipfile

from relcheck.adapters.office import OfficeAdapter, normalise_xml

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _docx(path, body, media=b"\x89PNG-bytes"):
    xml = f'<?xml version="1.0" encoding="UTF-8"?>\n<w:document {W}><w:body>{body}</w:body></w:document>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", xml)
        z.writestr("word/media/image1.png", media)


def test_supports():
    a = OfficeAdapter()
    assert all(a.supports(f"x{e}") for e in (".docx", ".XLSX", ".pptx", ".odt", ".ods"))
    assert not a.supports("x.pdf") and not a.supports("x.txt")


def test_paragraph_per_line_and_runs_merged():
    body = ('<w:p w:rsidR="00A1" w14:paraId="1"><w:r><w:t>Hel</w:t></w:r><w:r><w:t>lo</w:t></w:r></w:p>'
            '<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>B</w:t></w:r><w:r><w:t>x</w:t></w:r></w:p>')
    out = normalise_xml(f'<w:document {W}>{body}</w:document>'.encode()).decode()
    assert "rsid" not in out and "paraId" not in out
    assert "<w:r><w:t>Hello</w:t></w:r>" in out  # merged
    assert "<w:r><w:rPr><w:b/></w:rPr><w:t>B</w:t></w:r><w:r><w:t>x</w:t></w:r>" in out  # differing format kept
    para_lines = [ln for ln in out.splitlines() if ln.startswith("<w:p")]
    assert len(para_lines) == 2


def test_rsid_only_change_gives_identical_view(tmp_path):
    _docx(tmp_path / "a.docx", '<w:p w:rsidR="1"><w:r><w:t>Hi</w:t></w:r></w:p>')
    _docx(tmp_path / "b.docx", '<w:p w:rsidR="2"><w:r w:rsidRPr="9"><w:t>H</w:t></w:r><w:r><w:t>i</w:t></w:r></w:p>')
    ad = OfficeAdapter()
    ad.build_views(tmp_path, "a.docx", tmp_path / ".relcheck/mirror")
    ad.build_views(tmp_path, "b.docx", tmp_path / ".relcheck/mirror")
    ra = (tmp_path / ".relcheck/mirror/a.docx/word/document.xml").read_bytes()
    rb = (tmp_path / ".relcheck/mirror/b.docx/word/document.xml").read_bytes()
    assert ra == rb


def test_build_views_keeps_media_and_lists_views(tmp_path):
    _docx(tmp_path / "r.docx", "<w:p><w:r><w:t> a </w:t></w:r></w:p>", media=b"BIN\r\n")
    f = OfficeAdapter().build_views(tmp_path, "r.docx", tmp_path / ".relcheck/mirror")
    assert f.adapter == "office" and f.path == "r.docx"
    assert f.views == [".relcheck/mirror/r.docx/word/document.xml",
                       ".relcheck/mirror/r.docx/word/media/image1.png"]
    assert (tmp_path / f.views[1]).read_bytes() == b"BIN\r\n"
    assert "> a <" in (tmp_path / f.views[0]).read_text()  # whitespace text preserved


def test_rebuild_removes_stale_parts_and_zip_slip(tmp_path):
    p = tmp_path / "r.docx"
    _docx(p, "<w:p/>")
    ad, mirror = OfficeAdapter(), tmp_path / ".relcheck/mirror"
    ad.build_views(tmp_path, "r.docx", mirror)
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", f"<w:document {W}/>")
        z.writestr("../evil.txt", "x")
    f = ad.build_views(tmp_path, "r.docx", mirror)
    assert f.views == [".relcheck/mirror/r.docx/word/document.xml"]
    assert not (tmp_path / "evil.txt").exists()
