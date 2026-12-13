import json
from datetime import datetime

from relcheck.model import Check, CheckType, Edge, Graph, Kind, Nature, Result, Section, Source, Status, exit_code
from relcheck.report.agent import format_agent_report, to_json
from relcheck.report.human import format_human_report, write_human_report


def _graph() -> Graph:
    s1 = Section(id="s1", file="export.py", lines=(12, 12))
    s2 = Section(id="s2", file="pdf_pages.py", lines=(10, 18), symbol="pdf_pages::read_page")
    e = Edge(id="e2", from_="s1", to="s2", kind=Kind.CONTRACT, nature=Nature.EXPLICIT,
             source=Source.AGENT, check=Check(CheckType.EXECUTABLE, "c.py"))
    return Graph([s1, s2], [e])


def test_agent_report_lists_failures_only():
    graph = _graph()
    results = [
        Result("e2", Status.FAIL, message="wrong page", expected="page 2 (Contents)",
               actual="page 3 (Chapter 1)", check="pytest checks/test_export_page.py",
               hint="read_page now counts from 1"),
        Result("e9", Status.PASS),
        Result("e8", Status.WARN, message="low confidence"),
    ]
    text = format_agent_report(results, graph)
    assert text.startswith("FAIL e2 [contract] export.py:12 -> pdf_pages.py:10-18 (read_page)\n")
    assert "  expected: page 2 (Contents)" in text
    assert "  actual:   page 3 (Chapter 1)" in text
    assert "  hint:     read_page now counts from 1" in text
    assert "low confidence" not in text
    assert text.rstrip().endswith("1 failed, 1 passed. Commit blocked.")


def test_agent_report_all_passed():
    assert format_agent_report([Result("e1", Status.PASS), Result("e2", Status.PASS)]).strip() == "2 passed."


def test_agent_report_without_graph_still_works():
    text = format_agent_report([Result("e2", Status.FAIL, message="x")])
    assert "FAIL e2 ? -> ?" in text


def test_json_output_round_trips():
    items = json.loads(to_json([Result("e2", Status.FAIL, expected="1", actual="2")]))
    assert items == [{"edge": "e2", "status": "fail", "message": "", "expected": "1",
                      "actual": "2", "check": "", "hint": "", "confidence": None}]


def test_human_report_sections_and_resolve_commands():
    results = [
        Result("e7", Status.NEEDS_HUMAN, message="orphan: section deleted",
               evidence={"resolve": ["relcheck relink e7 --from report.docx:88-93",
                                     "relcheck unlink e7"]}),
        Result("e8", Status.ERROR, message="check crashed"),
        Result("e3", Status.WARN, message="low confidence", confidence=0.42),
        Result("e1", Status.PASS),
    ]
    text = format_human_report(results, datetime(2026, 12, 12, 16, 40))
    assert text.startswith("# Relcheck report, 2026-12-12 16:40\n")
    assert "2 needs a human, 0 failed, 1 passed" in text
    assert "## Needs a human" in text and "## Warnings (do not block)" in text
    assert "- Resolve: `relcheck unlink e7`" in text
    assert "- Confidence: 0.42" in text


def test_human_report_empty_sections():
    text = format_human_report([Result("e1", Status.PASS)], datetime(2026, 1, 1, 0, 0))
    assert text.count("None.") == 2


def test_write_human_report_creates_file_and_pointer(tmp_path):
    path, pointer = write_human_report(tmp_path, [Result("e7", Status.NEEDS_HUMAN, message="x")],
                                       datetime(2026, 12, 12, 16, 40))
    assert path.parent == tmp_path / ".relcheck" / "reports"
    assert path.read_text(encoding="utf-8").startswith("# Relcheck report")
    assert pointer == "Human report: .relcheck/reports/20261212-164000.md"


def test_exit_codes_for_report_statuses():
    assert exit_code([Status.PASS, Status.WARN]) == 0
    assert exit_code([Status.PASS, Status.FAIL]) == 1
    assert exit_code([Status.FAIL, Status.NEEDS_HUMAN]) == 2
    assert exit_code([Status.ERROR]) == 2
