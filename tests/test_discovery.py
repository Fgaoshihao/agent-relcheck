import json
import zipfile

from relcheck.adapters.office import OfficeAdapter
from relcheck.discovery.llm import LlmDiscoverer
from relcheck.discovery.office_xml import OfficeXmlDiscoverer
from relcheck.model import CheckType, Config, File, Graph, Kind, LLMConfig, Nature, Source


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return File(rel, "text", [rel])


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
