"""Offline WTForms protocol tests. Never import the benchmark pilot or launch a model."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evaluation.long_chain import solve
from evaluation.long_chain.actions import apply_edits, parse_action


SOURCE = "src/wtforms/fields.py"
EDIT = {"path": SOURCE, "old": "size = 1", "new": "size = 2"}
DONE = {"done": True, "summary": "Adjusted size."}
RELATION = {"from": SOURCE + "::Field.process", "to": SOURCE + ":10-12", "rule": "Keep size."}


class ActionTests(unittest.TestCase):
    def test_single_object_and_complete_fences(self):
        for action in ({"read": [SOURCE, "tests/test_field.py"]}, {"edits": [EDIT]}, DONE):
            raw = json.dumps(action, indent=2)
            for answer in (raw, f"```json\n{raw}\n```", f"\r\n```\r\n{raw}\r\n```\r\n"):
                self.assertEqual(parse_action(answer), (action, False))

    def test_recover_only_the_observed_suffix_and_preserve_code(self):
        action = {"edits": [dict(EDIT, new='value = "你\\n好"\n# ```"}')]}
        raw = json.dumps(action)
        self.assertEqual(parse_action(raw + '"}'), (action, True))
        self.assertEqual(parse_action(raw), (action, False))
        for extra in ('"', "}", '"}"}', ' "}', "{}", raw, " trailing prose", '"} comment'):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                parse_action(raw + extra)
        with self.assertRaises(ValueError):
            parse_action(json.dumps(DONE) + '"}')
        with self.assertRaises(ValueError):
            parse_action(json.dumps({"read": [SOURCE]}) + '"}')

    def test_malformed_json_and_ambiguous_objects(self):
        raw = json.dumps({"edits": [EDIT]})
        for answer in (
            "", None, "null", "[]", "Here is my answer: " + raw,
            f"```json\n{raw}", f"```json\n{raw}\n```\ntext", f"```python\n{raw}\n```",
            raw.replace("size = 1", 'size = "1"') + '"}',
            '{"done":true,"done":true,"summary":"x"}',
            raw.replace('"old":', '"old":"x","old":') + '"}',
        ):
            with self.subTest(answer=answer), self.assertRaises(ValueError):
                parse_action(answer)

    def test_wrong_action_or_field_types(self):
        for obj in (
            {}, {"read": []}, {"read": SOURCE}, {"read": [SOURCE] * 5}, {"read": [False]},
            {"read": [SOURCE], "edits": [EDIT]}, dict(DONE, edits=[EDIT]), dict(DONE, extra=True),
            {"edits": []}, {"edits": EDIT}, {"edits": [None]}, {"edits": [{"path": SOURCE}]},
            {"edits": [dict(EDIT, extra=1)]}, {"edits": [dict(EDIT, old=42)]},
            {"edits": [dict(EDIT, new=False)]}, {"edits": [dict(EDIT, new=EDIT["old"])]},
            {"done": True}, dict(DONE, done=1), dict(DONE, summary=None), dict(DONE, summary=" "),
            dict(DONE, relation=[]), dict(DONE, relation=dict(RELATION, rule=1)),
            dict(DONE, relation=dict(RELATION, to=RELATION["from"])),
            dict(DONE, relation=dict(RELATION, to="tests/test_field.py:1-3")),
        ):
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                parse_action(json.dumps(obj))

    def test_historical_relation_schema_remains_available_for_replay(self):
        related = dict(DONE, relation=RELATION)
        self.assertEqual(parse_action(json.dumps(related), require_relation=True), (related, False))
        with self.assertRaisesRegex(ValueError, "relation"):
            parse_action(json.dumps(DONE), require_relation=True)
        with self.assertRaisesRegex(ValueError, "relation"):
            parse_action(json.dumps(related), require_relation=False)

    def test_paths_must_be_canonical(self):
        for path in ("../a.py", "/src/wtforms/a.py", "src/wtforms/../a.py", "src/wtforms/.git/a.py",
                     "src/wtforms/a.txt", "src/wtforms//a.py", "src/wtforms/./a.py",
                     "src/wtforms/a\\b.py", "src/wtforms/a\0.py", "src/wtforms/a.py:1.py"):
            for obj in ({"read": [path]}, {"edits": [dict(EDIT, path=path)]}):
                with self.subTest(obj=obj), self.assertRaises(ValueError):
                    parse_action(json.dumps(obj))
        with self.assertRaises(ValueError):
            parse_action(json.dumps({"edits": [dict(EDIT, path="tests/test_x.py")]}))


class EditTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "work"
        self.file = self.root / SOURCE
        self.file.parent.mkdir(parents=True)
        self.initial = "size = 1\n# aaa\n"
        self.file.write_text(self.initial, encoding="utf-8")

    def test_sequential_batch_and_new_file(self):
        create = dict(EDIT, path="src/wtforms/new.py", old="")
        apply_edits(self.root, [EDIT, dict(EDIT, old="size = 2", new="size = 3"), create])
        self.assertEqual(self.file.read_text(encoding="utf-8"), self.initial.replace("1", "3"))
        self.assertEqual((self.root / create["path"]).read_text(encoding="utf-8"), create["new"])

    def test_invalid_batches_cannot_modify_files(self):
        for last in (
            dict(EDIT, old="size = 2", new="size = 1"), dict(EDIT, old="aa"),
            dict(EDIT, old="not present"), dict(EDIT, old=""), dict(EDIT, old=EDIT["new"]),
            dict(EDIT, old="", path="src/wtforms/new.py", new="if"),
            dict(EDIT, old="", path="src/wtforms/missing/new.py"),
        ):
            with self.subTest(last=last), self.assertRaises((ValueError, SyntaxError)):
                apply_edits(self.root, [EDIT, last])
            self.assertEqual(self.file.read_text(encoding="utf-8"), self.initial)
            self.assertFalse((self.file.parent / "new.py").exists())

    def test_symlink_and_symlinked_directory_rejected(self):
        link = self.file.parent / "alias.py"
        folder = self.file.parent / "alias"
        try:
            link.symlink_to(self.file)
            folder.symlink_to(self.file.parent, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            if sys.platform == "win32":
                self.skipTest(f"Creating symlinks is unavailable: {exc}")
            raise
        for name in ("src/wtforms/alias.py", "src/wtforms/alias/fields.py"):
            with self.assertRaisesRegex(ValueError, "symlink"):
                apply_edits(self.root, [dict(EDIT, path=name)])
        self.assertEqual(self.file.read_text(encoding="utf-8"), self.initial)

    def solver(self, responses):
        solver = solve
        for name in ("prepare", "prompt", "call", "public", "read", "write"):
            mock = patch.object(solver, name)
            mock.start()
            self.addCleanup(mock.stop)
        solver.prepare.return_value = self.root
        solver.prompt.return_value = "Issue"
        solver.call.side_effect = responses
        solver.public.return_value = (True, "passed")
        cfg = {"max_turns_per_issue": 7, "max_actions_per_issue": 30}
        solver.read.side_effect = lambda path: cfg if path == solver.CONF else json.loads(path.read_text(encoding="utf-8"))
        solver.write.side_effect = lambda path, obj: path.write_text(json.dumps(obj), encoding="utf-8")
        return solver

    def test_stop_and_resume_after_identical_rejections_without_public_tests(self):
        noop = json.dumps({"edits": [dict(EDIT, new=EDIT["old"])]})
        solver = self.solver([noop] * 3)
        state = solver.solve("plain", 1)
        self.assertEqual(state["stopped"], "repeated_failure")
        self.assertEqual((state["rejected_actions"], state["repeated_failures"]), (3, 2))
        self.assertIn("identical old and new", solver.call.call_args_list[1].args[-1])
        self.assertIn("stops this phase", solver.call.call_args_list[2].args[-1])
        self.assertEqual(solver.solve("plain", 1), state)
        self.assertEqual(solver.call.call_count, 3)
        solver.public.assert_not_called()

    def test_success_resets_streak_and_tests_only_the_changed_batch(self):
        answer = json.dumps({"edits": [EDIT]}) + '"}'
        solver = self.solver(["{", "{", answer, "{", json.dumps(DONE)])
        state = solver.solve("plain", 1)
        self.assertTrue(state["finished"])
        self.assertEqual((state["repaired_actions"], state["rejected_actions"], state["repeated_failures"]),
                         (1, 3, 1))
        self.assertEqual(state["used"], 2)
        solver.public.assert_called_once_with(self.root, "1-3")
        self.assertEqual(self.file.read_text(encoding="utf-8"), self.initial.replace("1", "2"))
