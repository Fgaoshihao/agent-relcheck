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


def test_index_roundtrip_per_view_baselines():
    from relcheck.model import File, Index, index_from_dict, index_to_dict
    i = Index([File("report.docx", "office",
                    [".relcheck/mirror/report.docx/word/document.xml"],
                    {".relcheck/mirror/report.docx/word/document.xml": "abc123"})])
    assert index_from_dict(index_to_dict(i)) == i
    assert i.get("report.docx").adapter == "office"


def test_config_keeps_extra_llm_options():
    from relcheck.model import config_to_dict
    d = {"llm": {"provider": "deepseek", "model": "deepseek-chat", "api_key_env": "DSH_KEY"}}
    c = config_from_dict(d)
    assert c.llm.options == {"api_key_env": "DSH_KEY"}
    assert config_to_dict(c)["llm"]["api_key_env"] == "DSH_KEY"
    assert config_from_dict(config_to_dict(c)) == c


def test_exit_code_and_ids():
    from relcheck.model import Status, exit_code
    assert exit_code([Status.PASS, Status.WARN]) == 0
    assert exit_code([Status.PASS, Status.FAIL]) == 1
    assert exit_code([Status.FAIL, Status.ERROR]) == 2
    g = Graph([Section("s1", "a.py", (1, 2))], [])
    assert g.new_id("s") == "s2" and g.new_id("e") == "e1"
