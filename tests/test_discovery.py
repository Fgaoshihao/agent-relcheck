import json
import zipfile

from relcheck.adapters.office import OfficeAdapter
from relcheck.discovery.llm import LlmDiscoverer
from relcheck.discovery.office_xml import OfficeXmlDiscoverer
from relcheck.discovery.python_ast import PythonAstDiscoverer
from relcheck.model import CheckType, Config, File, Graph, Kind, LLMConfig, Nature, Source


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return File(rel, "text", [rel])


def _pdf_repo(tmp_path):
    return [
        _w(tmp_path, "pdf_pages.py", "def read_page(pdf, n):\n    return pdf[n]\n"),
        _w(tmp_path, "app/preview.py",
           "from pdf_pages import read_page\n\ndef preview(pdf, n):\n    return read_page(pdf, n)\n"),
        _w(tmp_path, "app/export.py",
           "import pdf_pages as pp\n\ndef export(pdf, n):\n    return pp.read_page(pdf, n)\n\nlogo = 'assets/logo.txt'\n"),
        _w(tmp_path, "assets/logo.txt", "logo\n"),
    ]


def test_python_call_edges(tmp_path):
    files = _pdf_repo(tmp_path)
    secs, edges = PythonAstDiscoverer().discover(tmp_path, files, Graph())
    by_id = {s.id: s for s in secs}
    calls = [e for e in edges if e.kind == Kind.CONTRACT]
    assert len(calls) == 2
    for e in calls:
        assert by_id[e.to].symbol == "pdf_pages::read_page" and by_id[e.to].lines == (1, 2)
        assert (e.nature, e.source, e.check.type, e.check.spec) == (
            Nature.EXPLICIT, Source.AST, CheckType.STATIC, "signature")
    assert {by_id[e.from_].symbol for e in calls} == {"preview::preview", "export::export"}
    assert len({s.id for s in secs}) == len(secs)  # callee section shared


def test_python_path_edge_and_idempotent(tmp_path):
    files = _pdf_repo(tmp_path)
    secs, edges = PythonAstDiscoverer().discover(tmp_path, files, Graph())
    res = [e for e in edges if e.kind == Kind.RESOURCE]
    assert len(res) == 1 and res[0].check.spec == "exists:assets/logo.txt"
    g = Graph(secs, edges)
    assert PythonAstDiscoverer().discover(tmp_path, files, g) == ([], [])


def test_python_skips_syntax_errors_and_unknown_calls(tmp_path):
    files = [_w(tmp_path, "bad.py", "def (:\n"), _w(tmp_path, "ok.py", "def f():\n    print(1)\n")]
    assert PythonAstDiscoverer().discover(tmp_path, files, Graph()) == ([], [])


def test_office_embed_edge(tmp_path):
    W = 'xmlns:w="w" xmlns:r="r"'
    with zipfile.ZipFile(tmp_path / "d.docx", "w") as z:
        z.writestr("word/document.xml",
                   f'<w:document {W}><w:body><w:p><w:r><w:t>hi</w:t></w:r></w:p>'
                   '<w:p><w:drawing><a:blip r:embed="rId5"/></w:drawing></w:p></w:body></w:document>')
        z.writestr("word/_rels/document.xml.rels",
                   '<Relationships><Relationship Id="rId5" Type="image" Target="media/image1.png"/>'
                   '<Relationship Id="rId6" Type="hyperlink" Target="http://x" TargetMode="External"/></Relationships>')
        z.writestr("word/media/image1.png", b"\x89PNG")
    f = OfficeAdapter().build_views(tmp_path, "d.docx", tmp_path / ".relcheck/mirror")
    secs, edges = OfficeXmlDiscoverer().discover(tmp_path, [f], Graph())
    assert len(edges) == 1
    e = edges[0]
    by_id = {s.id: s for s in secs}
    assert by_id[e.from_].file.endswith("word/document.xml") and by_id[e.from_].lines == (3, 3)
    assert by_id[e.to].file.endswith("word/media/image1.png") and by_id[e.to].lines == (1, 1)
    assert (e.kind, e.source, e.check.spec) == (Kind.RESOURCE, Source.XML, f"exists:{by_id[e.to].file}")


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
    assert (e.nature, e.source, e.kind, e.check.type) == (Nature.IMPLICIT, Source.LLM, Kind.DOCS, CheckType.LLM)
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
