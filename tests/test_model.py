from relcheck.model import Status
from relcheck.model import (Action, CheckType, Graph, Kind, Section, Source, Check, Edge,
                            graph_from_dict, graph_to_dict, config_from_dict)


def test_graph_roundtrip():
    g = Graph(
        [Section("s1", "pdf_pages.py", (10, 18), "pdf_pages::read_page"), Section("s2", "export.py", (12, 12))],
        [Edge("e1", "s2", "s1", Kind.CODE, Source.AGENT, Check(CheckType.STATIC, "exists"))],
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


def test_old_graph_with_nature_key_still_loads():
    d = {"sections": [{"id": "s1", "file": "a.md", "lines": [1, 2]}, {"id": "s2", "file": "b.md", "lines": [1, 1]}],
         "edges": [{"id": "e1", "from": "s1", "to": "s2", "kind": "docs", "nature": "implicit",
                    "source": "llm", "check": {"type": "llm", "spec": "same"}}]}
    g = graph_from_dict(d)
    assert g.edges[0].kind is Kind.DOCS and "nature" not in graph_to_dict(g)["edges"][0]


def test_old_ast_edge_keeps_its_source_and_check():
    data = {"sections": [{"id": "s1", "file": "a.py", "lines": [1, 2]},
                         {"id": "s2", "file": "b.py", "lines": [1, 1]}],
            "edges": [{"id": "e1", "from": "s1", "to": "s2", "kind": "contract",
                       "nature": "explicit", "source": "ast",
                       "check": {"type": "static", "spec": "signature"}}]}
    edge = graph_to_dict(graph_from_dict(data))["edges"][0]
    assert edge["source"] == "ast"
    assert edge["check"]["spec"] == "signature"
    assert "nature" not in edge


def test_needs_human_blocking_is_one_switch(monkeypatch):
    from relcheck import model
    assert model.exit_code([Status.NEEDS_HUMAN]) == 2
    monkeypatch.setattr(model, "NEEDS_HUMAN_BLOCKS", False)
    assert model.exit_code([Status.NEEDS_HUMAN]) == 0
    assert model.exit_code([Status.ERROR]) == 2
