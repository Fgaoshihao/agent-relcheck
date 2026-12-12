from relcheck.model import (Action, CheckType, Graph, Kind, Nature, Section, Source, Check, Edge,
                            graph_from_dict, graph_to_dict, config_from_dict)


def test_graph_roundtrip():
    g = Graph(
        [Section("s1", "pdf_pages.py", (10, 18), "pdf_pages::read_page"), Section("s2", "export.py", (12, 12))],
        [Edge("e1", "s2", "s1", Kind.CODE, Nature.EXPLICIT, Source.AST, Check(CheckType.STATIC, "signature"))],
    )
    d = graph_to_dict(g)
    assert d["edges"][0]["from"] == "s2" and d["edges"][0]["kind"] == "code"
    assert graph_from_dict(d) == g


def test_config_defaults():
    c = config_from_dict({"llm": {"provider": "claude"}})
    assert c.llm.confidence_threshold == 0.8 and c.llm.mode == "api"


def test_cli_stub_imports():
    import relcheck.cli, relcheck.engine  # noqa: F401
    assert Action.SAME.value == "same"
