import json
import zipfile

from relcheck.adapters.office import OfficeAdapter
from relcheck.discovery.llm import LlmDiscoverer
from relcheck.discovery.office_xml import OfficeXmlDiscoverer
from relcheck.model import CheckType, Config, File, Graph, Kind, LLMConfig, Source


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return File(rel, "text", [rel])


W = 'xmlns:w="w" xmlns:r="r"'


def _office(tmp_path, name, parts):
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(tmp_path / name, "w") as z:
        for k, v in parts.items():
            z.writestr(k, v)
    return OfficeAdapter().build_views(tmp_path, name, tmp_path / ".relcheck/mirror")


def _tracked(tmp_path, *names):
    out = []
    for n in names:
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / n).write_bytes(b"data\n")
        out.append(File(n, "binary" if n.endswith((".png", ".xlsx")) else "text", [n]))
    return out


def test_office_internal_links_are_not_tracked(tmp_path):
    f = _office(tmp_path, "d.docx", {
        "word/document.xml": f'<w:document {W}><w:body><w:p><w:drawing><a:blip r:embed="rId5"/></w:drawing></w:p></w:body></w:document>',
        "word/_rels/document.xml.rels": '<Relationships><Relationship Id="rId5" Type="image" Target="media/image1.png"/>'
                                        '<Relationship Id="rId6" Type="hyperlink" Target="http://x" TargetMode="External"/></Relationships>',
        "word/media/image1.png": b"\x89PNG"})
    assert OfficeXmlDiscoverer().discover(tmp_path, [f], Graph()) == ([], [])


def test_office_external_rel_to_repo_file(tmp_path):
    f = _office(tmp_path, "docs/d.docx", {
        "word/document.xml": f'<w:document {W}><w:body><w:p><w:r><w:t>x</w:t></w:r></w:p><w:p><w:hyperlink r:id="rId7"/></w:p>'
                             '<w:p><w:hyperlink r:id="rId8"/></w:p></w:body></w:document>',
        "word/_rels/document.xml.rels": '<Relationships>'
            '<Relationship Id="rId7" Type="hyperlink" Target="../data/my%20fig.png" TargetMode="External"/>'
            '<Relationship Id="rId8" Type="hyperlink" Target="https://example.com" TargetMode="External"/></Relationships>'})
    others = _tracked(tmp_path, "data/my fig.png")
    secs, edges = OfficeXmlDiscoverer().discover(tmp_path, [f, *others], Graph())
    assert len(edges) == 1
    e = edges[0]
    by_id = {s.id: s for s in secs}
    assert by_id[e.from_].file.endswith("word/document.xml") and by_id[e.from_].lines == (3, 3)
    assert by_id[e.to].file == "data/my fig.png"
    assert (e.kind, e.source, e.check.type) == (Kind.RESOURCE, Source.XML, CheckType.LLM)


def test_office_external_target_missing_in_repo_is_skipped(tmp_path):
    f = _office(tmp_path, "d.docx", {
        "word/document.xml": f'<w:document {W}><w:body><w:p><w:hyperlink r:id="rId7"/></w:p></w:body></w:document>',
        "word/_rels/document.xml.rels": '<Relationships><Relationship Id="rId7" Type="hyperlink" Target="nope.png" TargetMode="External"/></Relationships>'})
    assert OfficeXmlDiscoverer().discover(tmp_path, [f], Graph()) == ([], [])


def test_word_includetext_field(tmp_path):
    f = _office(tmp_path, "d.docx", {
        "word/document.xml": f'<w:document {W}><w:body><w:p><w:r><w:instrText xml:space="preserve"> INCLUDETEXT "notes\\\\part.md" \\* MERGEFORMAT </w:instrText></w:r></w:p>'
                             '<w:p><w:fldSimple w:instr=" INCLUDEPICTURE &quot;img/a.png&quot; "/></w:p></w:body></w:document>'})
    others = _tracked(tmp_path, "notes/part.md", "img/a.png")
    secs, edges = OfficeXmlDiscoverer().discover(tmp_path, [f, *others], Graph())
    by_id = {s.id: s for s in secs}
    assert sorted(by_id[e.to].file for e in edges) == ["img/a.png", "notes/part.md"]
    assert all(e.check.type is CheckType.LLM for e in edges)


def test_excel_external_link(tmp_path):
    f = _office(tmp_path, "book.xlsx", {
        "xl/externalLinks/externalLink1.xml": '<externalLink><externalBook xmlns:r="r" r:id="rId1"/></externalLink>',
        "xl/externalLinks/_rels/externalLink1.xml.rels": '<Relationships><Relationship Id="rId1" Type="externalLinkPath" Target="file:///C:/Users/me/proj/data/prices.xlsx" TargetMode="External"/></Relationships>'})
    others = _tracked(tmp_path, "data/prices.xlsx")
    secs, edges = OfficeXmlDiscoverer().discover(tmp_path, [f, *others], Graph())
    assert len(edges) == 1
    assert {s.id: s for s in secs}[edges[0].to].file == "data/prices.xlsx"


class FakeClient:
    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def complete(self, prompt, system=""):
        self.calls += 1
        return self.reply


def _docs(tmp_path):
    return [
        _w(tmp_path, "README.md", "The export command writes pages with page_index starting at one.\n"),
        _w(tmp_path, "docs/usage.md", "Use the export command; page_index starts at one for pages.\n"),
        _w(tmp_path, "docs/other.md", "Completely unrelated gardening notes.\n"),
    ]


def _cfg(t=0.8):
    return Config(LLMConfig(confidence_threshold=t))


def test_llm_accepts_confident(tmp_path):
    reply = json.dumps({"related": True, "confidence": 0.9, "kind": "docs", "check": "Both agree on page_index base."})
    client = FakeClient(reply)
    secs, edges = LlmDiscoverer(client, _cfg(), min_shared=3).discover(tmp_path, _docs(tmp_path), Graph())
    assert client.calls == 1  # filter drops the unrelated pair
    e = edges[0]
    assert (e.source, e.kind, e.check.type) == (Source.LLM, Kind.DOCS, CheckType.LLM)
    assert e.check.spec == "Both agree on page_index base."


def test_llm_rejects_low_confidence_unrelated_and_garbage(tmp_path):
    files = _docs(tmp_path)
    for reply in (json.dumps({"related": True, "confidence": 0.5, "check": "x"}),
                  json.dumps({"related": False, "confidence": 0.99}),
                  "not json at all"):
        assert LlmDiscoverer(FakeClient(reply), _cfg(), min_shared=3).discover(tmp_path, files, Graph()) == ([], [])


def test_llm_provider_error_is_swallowed(tmp_path):
    class Boom:
        def complete(self, prompt, system=""):
            raise RuntimeError("down")

    assert LlmDiscoverer(Boom(), _cfg(), min_shared=3).discover(tmp_path, _docs(tmp_path), Graph()) == ([], [])


def test_llm_respects_max_pairs(tmp_path):
    client = FakeClient("{}")
    LlmDiscoverer(client, _cfg(), min_shared=1, max_pairs=1).discover(tmp_path, _docs(tmp_path), Graph())
    assert client.calls == 1
