from relcheck.diff import apply_changes, map_changes, map_section
from relcheck.model import Action, Edge, FileDiff, Graph, Hunk, Section

S = lambda a, b: Section("s1", "f.py", (a, b))
D = lambda *h: FileDiff("f.py", list(h))


def run(a, b, *hunks):
    c = map_section(S(a, b), D(*hunks))
    return c.action, c.lines


def test_no_diff_same():
    assert map_section(S(5, 9), None).action == Action.SAME
    assert run(5, 9) == (Action.SAME, (5, 9))


def test_insertion_above_shifts():  # plan example: +3 lines, 40-45 -> 43-48
    assert run(40, 45, Hunk(10, 0, 11, 3)) == (Action.SHIFTED, (43, 48))


def test_deletion_above_shifts_back():
    assert run(40, 45, Hunk(10, 2, 9, 0)) == (Action.SHIFTED, (38, 43))


def test_hunk_below_same():
    assert run(10, 20, Hunk(30, 1, 30, 4)) == (Action.SAME, (10, 20))


def test_equal_size_edit_above_same():
    assert run(10, 20, Hunk(2, 3, 2, 3)) == (Action.SAME, (10, 20))


def test_edit_inside():
    assert run(10, 20, Hunk(12, 2, 12, 5)) == (Action.EDITED, (10, 23))


def test_insert_inside():
    assert run(10, 20, Hunk(14, 0, 15, 2)) == (Action.EDITED, (10, 22))


def test_insert_at_edges_touches():
    assert run(10, 20, Hunk(9, 0, 10, 1))[0] == Action.EDITED   # just before
    assert run(10, 20, Hunk(20, 0, 21, 1)) == (Action.EDITED, (10, 21))  # after last line
    assert run(10, 20, Hunk(21, 0, 22, 1))[0] == Action.SAME     # one line away


def test_insert_before_edge_shifts_range():
    assert run(10, 20, Hunk(9, 0, 10, 2)) == (Action.EDITED, (12, 22))


def test_adjacent_replace_edits():
    assert run(10, 20, Hunk(8, 2, 8, 2))[0] == Action.EDITED
    assert run(10, 20, Hunk(21, 1, 21, 1))[0] == Action.EDITED
    assert run(10, 20, Hunk(22, 1, 22, 1))[0] == Action.SAME


def test_overlap_start_and_end():
    assert run(10, 20, Hunk(8, 4, 8, 2)) == (Action.EDITED, (8, 18))
    assert run(10, 20, Hunk(19, 4, 19, 1)) == (Action.EDITED, (10, 19))


def test_fully_deleted():
    assert run(10, 12, Hunk(9, 5, 8, 0)) == (Action.DELETED, None)
    assert run(10, 12, Hunk(10, 3, 9, 0))[0] == Action.DELETED


def test_deleted_in_two_hunks():
    assert run(10, 13, Hunk(10, 2, 9, 0), Hunk(12, 2, 10, 0))[0] == Action.DELETED


def test_replaced_wholly_is_edited():
    assert run(10, 12, Hunk(10, 3, 10, 5)) == (Action.EDITED, (10, 14))


def test_partial_delete_edited():
    assert run(10, 20, Hunk(18, 3, 17, 0)) == (Action.EDITED, (10, 17))
    assert run(5, 7, Hunk(5, 2, 4, 0)) == (Action.EDITED, (5, 5))


def test_multiple_hunks_above_and_inside():
    c = run(40, 50, Hunk(5, 1, 5, 3), Hunk(10, 3, 12, 0), Hunk(45, 1, 42, 2))
    assert c == (Action.EDITED, (39, 50))  # +2 -3 above => 39..49, +1 inside


def test_binary():
    d = FileDiff("f.py", [], binary_changed=True)
    assert map_section(Section("b", "f.py", (1, 1)), d).action == Action.EDITED
    assert map_section(Section("b", "f.py", (1, 1)), FileDiff("f.py")).action == Action.SAME


def test_other_file_unaffected_and_apply():
    g = Graph([Section("s1", "f.py", (10, 12)), Section("s2", "g.py", (1, 3)),
               Section("s3", "f.py", (30, 35))])
    ch = map_changes(g.sections, [D(Hunk(5, 0, 6, 2), Hunk(10, 3, 12, 0))])
    assert [c.action for c in ch] == [Action.DELETED, Action.SAME, Action.SHIFTED]
    apply_changes(g, ch)
    assert g.section("s3").lines == (29, 34) and g.section("s3").change == Action.SHIFTED
    assert g.section("s1").change == Action.DELETED and g.section("s1").lines == (10, 12)
