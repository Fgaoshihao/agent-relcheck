from pathlib import Path

from relcheck.checks.base import CheckContext
from relcheck.checks.static import StaticRunner
from relcheck.model import (Check, CheckType, Config, Edge, Kind, Nature, Section, Source,
                            Status)


def run(callee, caller, old=None, spec="signature", root=Path("."), file="a.py"):
    to = Section("s1", file, (1, 5), symbol="m::f")
    frm = Section("s2", "b.py", (10, 20))
    edge = Edge("e1", "s2", "s1", Kind.CODE, Nature.EXPLICIT, Source.AST,
                Check(CheckType.STATIC, spec))
    ctx = CheckContext(root, Config(), frm, to, {"s1": old} if old else {},
                       {"s1": callee, "s2": caller})
    return StaticRunner().run(edge, ctx)


def test_ok():
    assert run("def f(pdf, n, *, k=1): ...", "f(p, 2, k=3)\nf(p, n=1)").status == Status.PASS


def test_missing_arg_with_hint_and_line():
    r = run("def f(pdf, n, scale): ...", "x = 1\nf(p, 2)", old="def f(pdf, n): ...")
    assert r.status == Status.FAIL
    assert "scale" in r.message and "b.py:11" in r.hint and "f(pdf, n)" in r.hint
    assert r.expected == "f(pdf, n, scale)" and r.actual == "f(p, 2)"


def test_unexpected_keyword_and_too_many():
    assert run("def f(a): ...", "f(1, b=2)").status == Status.FAIL
    assert run("def f(a): ...", "f(1, 2)").status == Status.FAIL


def test_method_and_starargs():
    assert run("    def f(self, a): ...", "o.f(1)").status == Status.PASS
    assert run("def f(a, b): ...", "f(*xs)").status == Status.PASS


def test_function_gone_and_syntax_error():
    assert run("def g(): ...", "f()").status == Status.FAIL
    assert run("def (", "f()").status == Status.ERROR


def test_unknown_spec_and_exists(tmp_path):
    assert run("", "", spec="nope").status == Status.ERROR
    assert run("", "", spec="exists", root=tmp_path).status == Status.FAIL
    (tmp_path / "a.py").write_text("x")
    assert run("", "", spec="exists", root=tmp_path).status == Status.PASS
    assert run("", "", spec="exists:zzz", root=tmp_path).status == Status.FAIL
