import json

from relcheck.model import Check, CheckType, Edge, Kind, Nature, Section, Source
from relcheck.repair import attempt_repair
from relcheck.repair.code import CodeRepairer, find_symbol, find_text
from relcheck.repair.llm import LLMRepairer, candidates


def edge(nature=Nature.EXPLICIT):
    return Edge("e1", "s1", "s2", Kind.CONTRACT, nature, Source.AST, Check(CheckType.STATIC, "signature"))


class FakeClient:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def complete(self, prompt, system=""):
        self.calls.append(prompt)
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)

    def judge(self, q, e):  # pragma: no cover
        raise AssertionError


def write(tmp_path, name, text):
    (tmp_path / name).write_text(text, encoding="utf-8")


SRC = '''import os


@deco
def other():
    pass


class A:
    def read_page(self, n):
        return n


def read_page(pdf, n):
    return pdf[n]
'''


def test_find_symbol():
    assert find_symbol(SRC, "m::read_page") == (14, 15)
    assert find_symbol(SRC, "m::A.read_page") == (10, 11)
    assert find_symbol(SRC, "other") == (4, 6)  # includes decorator
    assert find_symbol(SRC, "missing") is None
    assert find_symbol("def (", "x") is None


def test_find_text_unique_and_ambiguous():
    lines = ["a", "  b ", "c", "b", "c"]
    assert find_text(lines, "a\nb") == (1, 2)
    assert find_text(lines, "b\nc") is None
    assert find_text(lines, "zzz") is None
    assert find_text(lines, "\n\n") is None


def test_code_repair_renamed_position(tmp_path):
    write(tmp_path, "pdf_pages.py", "# new header\n" * 5 + SRC)
    orphan = Section("s2", "pdf_pages.py", (1, 2), symbol="pdf_pages::read_page")
    r = CodeRepairer().repair(tmp_path, orphan, edge(), "def read_page(pdf, n):\n    return pdf[n - 1]")
    assert r and r.new_lines == (19, 20) and r.method == "code" and r.confidence == 1.0 and r.file is None


def test_code_repair_by_text_and_moved_file(tmp_path):
    write(tmp_path, "a.md", "nothing here\n")
    write(tmp_path, "b.md", "intro\nPage numbering\nstarts at 1\n")
    orphan = Section("s2", "a.md", (1, 2))
    old = "Page numbering\nstarts at 1"
    assert CodeRepairer().repair(tmp_path, orphan, edge(), old) is None
    r = CodeRepairer(["b.md"]).repair(tmp_path, orphan, edge(), old)
    assert r and r.file == "b.md" and r.new_lines == (2, 3)


def test_code_repair_missing_file(tmp_path):
    assert CodeRepairer().repair(tmp_path, Section("s", "nope.py", (1, 1)), edge(), "x") is None


def test_candidates_rank_similar_first():
    lines = ["alpha", "beta", "gamma", "Page numbering now", "starts at one", "omega"]
    best = candidates(lines, "Page numbering\nstarts at 1")[0]
    assert best[0] <= 4 <= best[1]


def test_llm_repair_picks_candidate(tmp_path):
    write(tmp_path, "r.md", "intro\n\nPage numbering now\nstarts at one\n\nend\n")
    client = FakeClient({"candidate": 1, "confidence": 0.9, "explanation": "rewritten"})
    orphan = Section("s2", "r.md", (10, 11))
    r = LLMRepairer(client=client).repair(tmp_path, orphan, edge(Nature.IMPLICIT), "Page numbering\nstarts at 1")
    assert r and r.method == "llm" and r.confidence == 0.9
    assert "Page numbering" in client.calls[0]
    a, b = r.new_lines
    assert a <= 3 and b >= 3


def test_llm_repair_none_and_bad_candidate(tmp_path):
    write(tmp_path, "r.md", "x\ny\n")
    o = Section("s2", "r.md", (1, 1))
    for reply in ({"candidate": None, "confidence": 0.1}, {"candidate": 99, "confidence": 0.9}):
        assert LLMRepairer(client=FakeClient(reply)).repair(tmp_path, o, edge(), "x") is None
    assert LLMRepairer(client=FakeClient("x")).repair(tmp_path, Section("s", "gone.md", (1, 1)), edge(), "x") is None


def test_chain_code_first_then_llm_then_human(tmp_path):
    write(tmp_path, "r.md", "intro\nPage numbering\nstarts at 1\n")
    orphan = Section("s2", "r.md", (7, 8))
    old = "Page numbering\nstarts at 1"
    high = LLMRepairer(client=FakeClient({"candidate": 1, "confidence": 0.9}))
    low = LLMRepairer(client=FakeClient({"candidate": 1, "confidence": 0.42}))

    out = attempt_repair(tmp_path, orphan, edge(), old, CodeRepairer(), high, 0.8)
    assert out.repair.method == "code" and not out.needs_human

    changed = Section("s2", "r.md", (7, 8))
    out = attempt_repair(tmp_path, changed, edge(), "totally different", CodeRepairer(), high, 0.8)
    assert out.repair.method == "llm" and out.code_note == "no matching text found"

    out = attempt_repair(tmp_path, changed, edge(), "totally different", CodeRepairer(), low, 0.8)
    assert out.needs_human and "0.42" in out.llm_note and "0.80" in out.llm_note

    out = attempt_repair(tmp_path, changed, edge(), "totally different", CodeRepairer(), None, 0.8)
    assert out.needs_human and out.llm_note == "no LLM configured"


def test_chain_implicit_skips_code_and_crash_is_human(tmp_path):
    write(tmp_path, "r.md", "Page numbering\nstarts at 1\n")
    orphan = Section("s2", "r.md", (7, 8))
    old = "Page numbering\nstarts at 1"
    out = attempt_repair(tmp_path, orphan, edge(Nature.IMPLICIT), old, CodeRepairer(), None, 0.8)
    assert out.code_note.startswith("skipped") and out.needs_human

    class Boom(CodeRepairer):
        def repair(self, *a):
            raise RuntimeError("x")

    out = attempt_repair(tmp_path, orphan, edge(), old, Boom(), LLMRepairer(client=FakeClient("not json")), 0.8)
    assert out.needs_human and out.code_note == "crashed: x" and out.llm_note.startswith("crashed")
