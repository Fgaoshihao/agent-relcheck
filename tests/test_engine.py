"""End-to-end smoke tests (WP10) on a tiny fixture repo built in a temp dir.

Scenario from the plan: `read_page` switches from 0-based to 1-based pages (same signature,
new behaviour) and `export.py` is not updated; plus a `.docx` that documents the rule.
LLM calls are mocked.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from relcheck.cli import main
from relcheck.engine import Engine, normalise
from relcheck.llm.client import LLMClient, Verdict
from relcheck.model import Action, CheckType, EdgeState, Kind, Status

PDF_PAGES = '''PAGES = ["Cover", "Contents", "Chapter 1"]


def read_page(pages, n):
    """Return page n, counted from 0."""
    return pages[n]
'''

EXPORT = '''from pdf_pages import PAGES, read_page


def export_page(n):
    """Export page n as the user numbers it (from 1)."""
    return read_page(PAGES, n - 1)
'''

CHECK = '''import json, os, sys
sys.path.insert(0, os.getcwd())
from export import export_page
got = export_page(2)
if got != "Contents":
    print(json.dumps({"expected": "export of page 2 returns page 2 (Contents)",
                      "actual": f"returned {got}",
                      "hint": "read_page may have changed how it counts pages"}))
    sys.exit(1)
'''

DOC_PARAS = ["Pdf reader manual", "Pages are counted from 0.", "Export uses the same numbering."]


def _docx(path: Path, paras: list[str]) -> None:
    body = "".join(f'<w:p w:rsidR="00A1"><w:r><w:t>{t}</w:t></w:r></w:p>' for t in paras)
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f"<w:body>{body}</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        z.writestr("word/document.xml", doc)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


class FakeLLM(LLMClient):
    def __init__(self, verdict=Verdict(True, 0.95, "consistent"), repair_reply='{"candidate": null, "confidence": 0}'):
        self.verdict = verdict
        self.repair_reply = repair_reply
        self.judged = 0

    def complete(self, prompt, system=""):
        return self.repair_reply

    def judge(self, question, evidence):
        self.judged += 1
        return self.verdict


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / "pdf_pages.py").write_text(PDF_PAGES, encoding="utf-8")
    (root / "export.py").write_text(EXPORT, encoding="utf-8")
    _docx(root / "manual.docx", DOC_PARAS)
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "base")
    return root


def _init_with_checks(root: Path, llm: LLMClient | None = None) -> Engine:
    eng = Engine(root, client=llm)
    eng.init(use_llm=False)
    (root / ".relcheck/checks").mkdir(parents=True, exist_ok=True)
    (root / ".relcheck/checks/e_export_page.py").write_text(CHECK, encoding="utf-8")
    eng.link("export.py::export_page", "pdf_pages.py::read_page", "contract",
             check_type="executable", spec=".relcheck/checks/e_export_page.py", source="human")
    return eng


def test_init_tracks_files_and_finds_no_python_edges(repo):
    index, graph, added = Engine(repo).init(use_llm=False)
    assert {f.path for f in index.files} == {"pdf_pages.py", "export.py", "manual.docx"}
    docx = index.get("manual.docx")
    assert ".relcheck/mirror/manual.docx/word/document.xml" in docx.views
    assert all(f.baselines for f in index.files)
    assert graph.edges == []  # Python call relationships are added by hand or by the LLM
    assert (repo / ".relcheck/.gitignore").read_text() == "mirror/\nstate/\nreports/\n"


def test_no_change_passes_with_nothing_run(repo):
    eng = _init_with_checks(repo)
    run = eng.check()
    assert run.results == [] and run.exit_code == 0


def test_python_behaviour_change_fails_then_fix_passes(repo):
    eng = _init_with_checks(repo)
    # same signature, now 1-based; caller not updated
    (repo / "pdf_pages.py").write_text(
        PDF_PAGES.replace("counted from 0", "counted from 1").replace("pages[n]", "pages[n - 1]"),
        encoding="utf-8")
    run = eng.check()
    by_check = {r.check: r for r in run.results}
    exe = by_check[".relcheck/checks/e_export_page.py"]
    assert exe.status is Status.FAIL
    assert exe.actual == "returned Cover"
    assert run.exit_code == 1
    text = run.agent_text()
    assert "FAIL" in text and "[contract]" in text and "export.py:4-6 -> pdf_pages.py:4-6 (read_page)" in text
    assert "Commit blocked." in text

    # failing edge stays stale: re-running without a fix fails again
    assert eng.check().exit_code == 1

    (repo / "export.py").write_text(EXPORT.replace("n - 1", "n"), encoding="utf-8")
    run = eng.check()
    assert run.exit_code == 0
    assert all(r.status is Status.PASS for r in run.results)
    assert all(e.state is EdgeState.SYNCED for e in eng.store.load_graph().edges)
    assert eng.check().results == []


def test_untouched_section_is_shifted_not_checked(repo):
    eng = _init_with_checks(repo)
    (repo / "pdf_pages.py").write_text("# header\n# more\n" + PDF_PAGES, encoding="utf-8")
    run = eng.check()
    assert run.results == []
    graph = eng.store.load_graph()
    sec = next(s for s in graph.sections if s.symbol == "pdf_pages::read_page")
    assert sec.lines == (6, 8) and sec.change is Action.SHIFTED


def test_crlf_rewrite_is_not_a_change(repo):
    p = repo / "export.py"
    # The fixture's write_text already produces CRLF on Windows.
    lf = EXPORT.encode("utf-8")
    p.write_bytes(lf)
    eng = _init_with_checks(repo)
    p.write_bytes(lf.replace(b"\n", b"\r\n"))
    assert eng.check().results == []
    assert normalise(b"a\r\nb\r") == b"a\nb\n"


DOC_VIEW = ".relcheck/mirror/manual.docx/word/document.xml"


def _doc_edge(eng: Engine, repo: Path):
    lines = (repo / DOC_VIEW).read_text(encoding="utf-8").splitlines()
    n = next(i for i, ln in enumerate(lines, 1) if "counted from 0" in ln)
    return eng.link(f"manual.docx:{n}", "pdf_pages.py::read_page", "docs"), n


def test_docx_change_runs_llm_check(repo):
    llm = FakeLLM(Verdict(False, 0.9, "manual says pages count from 1 but code counts from 0"))
    eng = _init_with_checks(repo, llm)
    e, _ = _doc_edge(eng, repo)
    assert e.check.type is CheckType.LLM
    _docx(repo / "manual.docx", [DOC_PARAS[0], "Pages are counted from 1.", DOC_PARAS[2]])
    run = eng.check()
    assert [r.edge_id for r in run.results] == [e.id]
    assert run.results[0].status is Status.FAIL and run.exit_code == 1
    assert llm.judged == 1


def test_docx_unsure_llm_warns_and_writes_human_report(repo):
    eng = _init_with_checks(repo, FakeLLM(Verdict(False, 0.4, "not sure")))
    _doc_edge(eng, repo)
    _docx(repo / "manual.docx", [DOC_PARAS[0], "Pages are counted from 1.", DOC_PARAS[2]])
    run = eng.check()
    assert run.results[0].status is Status.WARN and run.exit_code == 0
    assert run.human_report and run.human_report.exists()
    assert "Warnings" in run.human_report.read_text(encoding="utf-8")


def test_docx_paragraph_deleted_needs_human_then_relink(repo):
    eng = _init_with_checks(repo, FakeLLM())
    e, n = _doc_edge(eng, repo)
    _docx(repo / "manual.docx", [DOC_PARAS[0], DOC_PARAS[2], "Numbering starts at one."])
    run = eng.check()
    r = run.results[0]
    assert r.status is Status.NEEDS_HUMAN and run.exit_code == 2
    assert f"relcheck unlink {e.id}" in r.evidence["resolve"]
    report = run.human_report.read_text(encoding="utf-8")
    assert "Needs a human" in report and "Orphan" in report
    # still unresolved next time
    assert eng.check().exit_code == 2
    # a human relinks it to the new paragraph; the edge runs once and passes
    lines = (repo / DOC_VIEW).read_text(encoding="utf-8").splitlines()
    m = next(i for i, ln in enumerate(lines, 1) if "starts at one" in ln)
    eng.relink(e.id, frm=f"manual.docx:{m}")
    run = eng.check()
    assert [x.status for x in run.results] == [Status.PASS]
    assert eng.check().results == []


OTHER = "\n\ndef other(a):\n    x = a\n    y = x + 1\n    z = y * 2\n    return z\n"


def test_moved_function_is_repaired_by_code(repo):
    (repo / "pdf_pages.py").write_text(PDF_PAGES + OTHER, encoding="utf-8")
    eng = _init_with_checks(repo)
    head, func = PDF_PAGES.split("\n\n\n", 1)
    # read_page moves below other(): its old lines are a pure deletion in the diff
    (repo / "pdf_pages.py").write_text(head + OTHER + "\n\n" + func, encoding="utf-8")
    run = eng.check()
    assert any("repaired orphan" in n and "(code)" in n for n in run.notes), run.notes
    assert run.exit_code == 0, run.agent_text()
    sec = next(s for s in eng.store.load_graph().sections if s.symbol == "pdf_pages::read_page")
    lines = (repo / "pdf_pages.py").read_text().splitlines()
    assert lines[sec.lines[0] - 1].startswith("def read_page")


def test_unlink_removes_edge_and_unused_sections(repo):
    eng = _init_with_checks(repo, FakeLLM())
    e, _ = _doc_edge(eng, repo)
    eng.unlink(e.id)
    g = eng.store.load_graph()
    assert e.id not in {x.id for x in g.edges}
    assert DOC_VIEW not in {s.file for s in g.sections}


# --- CLI and hook ------------------------------------------------------------

def _cli(repo: Path, *args: str) -> int:
    return main(["-C", str(repo), *args])


def test_cli_flow_and_pre_commit_hook_blocks(repo, capsys, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1]))
    assert _cli(repo, "init", "--no-llm") == 0
    (repo / ".relcheck/checks/e_export_page.py").write_text(CHECK, encoding="utf-8")
    assert _cli(repo, "link", "export.py::export_page", "pdf_pages.py::read_page",
                "--kind", "contract", "--spec", ".relcheck/checks/e_export_page.py") == 0
    assert "executable" in capsys.readouterr().out
    _git(repo, "add", ".")
    assert _git(repo, "commit", "-qm", "relcheck setup").returncode == 0

    (repo / "pdf_pages.py").write_text(PDF_PAGES.replace("pages[n]", "pages[n - 1]"), encoding="utf-8")
    assert _cli(repo, "check", "--json") == 1
    items = json.loads(capsys.readouterr().out)
    assert any(i["status"] == "fail" and i["actual"] == "returned Cover" for i in items)

    # the real hook (shim -> python -m relcheck hook -> check) blocks the commit
    _git(repo, "add", "pdf_pages.py")
    env = dict(os.environ, PATH=os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"])
    proc = subprocess.run(["git", "commit", "-qm", "1-based"], cwd=repo, capture_output=True,
                          text=True, env=env)
    assert proc.returncode != 0
    assert "Commit blocked." in proc.stdout + proc.stderr

    (repo / "export.py").write_text(EXPORT.replace("n - 1", "n"), encoding="utf-8")
    _git(repo, "add", ".")
    proc = subprocess.run(["git", "commit", "-qm", "1-based, fixed"], cwd=repo,
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_cli_errors_are_reported(repo, capsys):
    assert _cli(repo, "check") == 2
    assert "relcheck init" in capsys.readouterr().err
    _cli(repo, "init", "--no-llm", "--no-hook")
    assert _cli(repo, "link", "nope.py", "export.py", "--kind", "code") == 2
    assert _cli(repo, "report") == 0
    assert "No human report" in capsys.readouterr().out


# -- staged check (what the pre-commit hook runs) ------------------------------------------

def _break_pdf_pages(repo: Path) -> None:
    (repo / "pdf_pages.py").write_text(
        PDF_PAGES.replace("counted from 0", "counted from 1").replace("pages[n]", "pages[n - 1]"),
        encoding="utf-8")


def test_staged_blocks_bad_change_even_if_worktree_has_the_fix(repo):
    eng = _init_with_checks(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "relcheck setup")
    _break_pdf_pages(repo)
    _git(repo, "add", "pdf_pages.py")                       # staged: callee changed, caller not
    (repo / "export.py").write_text(EXPORT.replace("n - 1", "n"), encoding="utf-8")  # fix only in worktree
    run = eng.check_staged()
    assert run.exit_code == 1
    assert any(r.status is Status.FAIL and r.actual == "returned Cover" for r in run.results)
    # the worktree check sees the fix and would have let the commit through
    assert Engine(repo).check().exit_code == 0


def test_staged_passes_when_the_fix_is_staged_too(repo):
    eng = _init_with_checks(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "relcheck setup")
    _break_pdf_pages(repo)
    (repo / "export.py").write_text(EXPORT.replace("n - 1", "n"), encoding="utf-8")
    _git(repo, "add", "pdf_pages.py", "export.py")
    run = eng.check_staged()
    assert run.exit_code == 0
    assert all(r.status is Status.PASS for r in run.results) and run.results


def test_staged_ignores_unstaged_breakage_and_failure_does_not_move_state(repo):
    eng = _init_with_checks(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "relcheck setup")
    _break_pdf_pages(repo)                                   # not staged
    assert eng.check_staged().results == []
    _git(repo, "add", "pdf_pages.py")
    assert eng.check_staged().exit_code == 1
    assert eng.check_staged().exit_code == 1                 # a blocked commit leaves the baseline at HEAD


def test_staged_pass_saves_state_for_the_next_check(repo):
    eng = _init_with_checks(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "relcheck setup")
    (repo / "pdf_pages.py").write_text("# header\n" + PDF_PAGES, encoding="utf-8")
    _git(repo, "add", "pdf_pages.py")
    assert eng.check_staged().results == []
    _git(repo, "commit", "-qm", "shift")
    assert eng.check_staged().results == []
    assert eng.check().results == []
    sec = next(s for s in eng.store.load_graph().sections if s.symbol == "pdf_pages::read_page")
    assert sec.lines == (5, 7)


def test_cli_check_staged_and_hook_blocks_real_commit(repo):
    eng = _init_with_checks(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "relcheck setup")
    from relcheck.hook import install_hook
    install_hook(repo)
    _break_pdf_pages(repo)
    _git(repo, "add", "pdf_pages.py")
    assert main(["-C", str(repo), "check", "--staged"]) == 1
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    p = subprocess.run(["git", "commit", "-qm", "break"], cwd=repo, capture_output=True, text=True, env=env)
    assert p.returncode != 0
    assert "FAIL" in p.stdout + p.stderr


def test_no_llm_office_link_needs_human(repo):
    """Without an LLM provider, a discovered Office -> file link is checked by a person."""
    import zipfile as zf
    (repo / "notes").mkdir()
    (repo / "notes/part.md").write_text("Pages count from 1.\n", encoding="utf-8")
    with zf.ZipFile(repo / "linked.docx", "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="w" xmlns:r="r"><w:body><w:p><w:r><w:instrText> INCLUDETEXT "notes/part.md" </w:instrText></w:r></w:p></w:body></w:document>')
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "docx")
    eng = Engine(repo)
    _, graph, added = eng.init()  # no provider configured: LLM discovery is skipped silently
    assert added == 1 and graph.edges[0].check.type is CheckType.LLM
    (repo / "notes/part.md").write_text("Pages count from 0.\n", encoding="utf-8")
    run = eng.check()
    assert [r.status for r in run.results] == [Status.NEEDS_HUMAN]
    assert run.exit_code == 2 and run.human_report and run.human_report.exists()


def test_staged_graph_ignores_unstaged_unlink_and_preserves_it(repo):
    eng = _init_with_checks(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "relcheck setup")
    _break_pdf_pages(repo)
    _git(repo, "add", "pdf_pages.py")
    eng.unlink(eng.store.load_graph().edges[0].id)  # only in the worktree
    local = eng.store.graph_path.read_bytes()
    assert eng.check_staged().exit_code == 1
    (repo / "export.py").write_text(EXPORT.replace("n - 1", "n"), encoding="utf-8")
    _git(repo, "add", "export.py")
    run = eng.check_staged()
    assert run.exit_code == 0 and [r.status for r in run.results] == [Status.PASS]
    assert eng.store.graph_path.read_bytes() == local


def test_staged_does_not_restore_deleted_check_from_head_or_worktree(repo):
    eng = _init_with_checks(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "relcheck setup")
    _break_pdf_pages(repo)
    _git(repo, "add", "pdf_pages.py")
    assert _git(repo, "rm", "--cached", ".relcheck/checks/e_export_page.py").returncode == 0
    run = eng.check_staged()
    assert run.exit_code == 2 and [r.status for r in run.results] == [Status.ERROR]


def test_staged_first_commit_checks_registered_edges(repo):
    assert _git(repo, "checkout", "-q", "--orphan", "first").returncode == 0
    eng = _init_with_checks(repo)
    _break_pdf_pages(repo)
    _git(repo, "add", ".")
    run = eng.check_staged()
    assert run.exit_code == 1 and run.results[0].actual == "returned Cover"


def test_staged_supports_entirely_local_graph(repo):
    eng = _init_with_checks(repo)
    _break_pdf_pages(repo)
    _git(repo, "add", "pdf_pages.py")
    assert eng.check_staged().exit_code == 1


def test_staged_missing_versioned_graph_is_reported(repo, capsys):
    _init_with_checks(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "relcheck setup")
    assert _git(repo, "rm", "--cached", ".relcheck/graph.json").returncode == 0
    assert _cli(repo, "check", "--staged") == 2
    assert "missing staged .relcheck/graph.json" in capsys.readouterr().err
