from pathlib import Path

from relcheck.checks.base import CheckContext
from relcheck.checks.static import StaticRunner
from relcheck.model import (Check, CheckType, Config, Edge, Kind, Nature, Section, Source,
                            Status)


def run(spec, root=Path("."), file="a.py"):
    to = Section("s1", file, (1, 5))
    frm = Section("s2", "b.py", (10, 20))
    edge = Edge("e1", "s2", "s1", Kind.RESOURCE, Nature.EXPLICIT, Source.XML,
                Check(CheckType.STATIC, spec))
    ctx = CheckContext(root, Config(), frm, to, {}, {"s1": "", "s2": ""})
    return StaticRunner().run(edge, ctx)


def test_unknown_spec_is_error():
    assert run("nope").status == Status.ERROR
    assert run("signature").status == Status.ERROR  # signature checks were removed


def test_exists(tmp_path):
    assert run("exists", root=tmp_path).status == Status.FAIL
    (tmp_path / "a.py").write_text("x")
    assert run("exists", root=tmp_path).status == Status.PASS
    assert run("exists:zzz", root=tmp_path).status == Status.FAIL
