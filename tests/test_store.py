import json

import pytest

from relcheck import model
from relcheck.model import (Check, CheckType, Edge, File, Graph, Index, Kind, Nature,
                            Section, Source)
from relcheck.store import Store, StoreError


def _graph():
    return Graph([Section("s1", "a.py", (1, 3), "m::f"), Section("s2", "b.py", (4, 6))],
                 [Edge("e1", "s1", "s2", Kind.CODE, Nature.EXPLICIT, Source.AST,
                       Check(CheckType.STATIC, "signature"))])


def test_missing_files_load_empty(tmp_path):
    s = Store(tmp_path)
    assert s.load_graph() == Graph()
    assert s.load_index() == Index()
    assert s.load_config().llm.confidence_threshold == 0.8


def test_init_creates_dirs(tmp_path):
    s = Store(tmp_path)
    assert not s.exists()
    s.init()
    s.init()
    assert (tmp_path / ".relcheck" / "checks").is_dir()


def test_graph_roundtrip_and_from_key(tmp_path):
    s = Store(tmp_path)
    g = _graph()
    s.save_graph(g)
    assert s.load_graph() == g
    raw = json.loads(s.graph_path.read_text(encoding="utf-8"))
    assert raw["edges"][0]["from"] == "s1"


def test_index_roundtrip(tmp_path):
    s = Store(tmp_path)
    i = Index([File("r.docx", "office", ["x/document.xml"], {"x/document.xml": "abc"})])
    s.save_index(i)
    assert s.load_index() == i


def test_config_roundtrip_keeps_extra_options(tmp_path):
    s = Store(tmp_path)
    c = model.config_from_dict({"llm": {"provider": "claude", "confidence_threshold": 0.5,
                                        "api_key_env": "K"}})
    s.save_config(c)
    c2 = s.load_config()
    assert c2 == c and c2.llm.options == {"api_key_env": "K"}


def test_corrupt_file_raises(tmp_path):
    s = Store(tmp_path)
    s.init()
    s.graph_path.write_text("{not json", encoding="utf-8")
    with pytest.raises(StoreError):
        s.load_graph()
    s.graph_path.write_text('{"sections": [{"id": "s1"}]}', encoding="utf-8")
    with pytest.raises(StoreError):
        s.load_graph()


def test_no_temp_files_left(tmp_path):
    s = Store(tmp_path)
    s.save_graph(_graph())
    s.save_graph(_graph())
    assert [p.name for p in s.dir.iterdir()] == ["graph.json"]
