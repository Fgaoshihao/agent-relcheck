"""Manifest mutation uses stable IDs even after an endpoint disappears."""

from pathlib import Path
import subprocess
import tempfile
import unittest

from relcheck.config import parse_config
from relcheck.registration import create, remove, update
from relcheck.staged import prepare


class ManifestMutationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "relations.toml"
        self.args = ("spec.md::md=#v1", "app.py::py=read", "test.py")
        for name, text in {
            "spec.md": "# Rule {#v1}\n",
            "app.py": "def read(): pass\n",
            "test.py": "raise RuntimeError('do not execute on edit')\n",
            "new.py": "FIRST = 1\ndef read2(): pass\n",
        }.items():
            (self.root / name).write_text(text, encoding="utf-8")
        create(*self.args, id="old", config=self.config)

    def edges(self):
        return parse_config(self.config.read_text(encoding="utf-8"))

    def test_retarget_and_replace_watch(self):
        (self.root / "app.py").unlink()
        node = "new.py::py=read2"
        watch = "new.py::const=FIRST"
        self.assertEqual(update("old", target=node, watch=[watch], config=self.config), "old")
        edge, = self.edges()
        self.assertEqual((edge.id, edge.target, edge.watch), ("old", node, (watch,)))
        update("old", source="spec.md", check=Path("new.py"), config=self.config)
        self.assertEqual(self.edges()[0].watch, (watch,))
        update("old", watch=[], config=self.config)
        edge, = self.edges()
        self.assertEqual((edge.source, edge.target, edge.check, edge.watch),
                         ("spec.md", node, "new.py", ()))

    def test_preserve_unrelated_entries_whitespace_and_comments(self):
        existing = self.config.read_text().replace("[[edges]]", "[[ edges ]] # header")
        existing = existing.replace('=#v1"', '=#v1" # heading')
        existing += 'watch = [\n  "spec.md::md=#v1", # nested\n] # end\n'
        neighbor = "# Keep\n" + self.config.read_text().replace('"old"', '"new"')
        self.config.write_bytes((existing + neighbor).replace("\n", "\r\n").encode())
        other = neighbor.replace("\n", "\r\n").encode()
        update("old", source="spec.md", watch=[], config=self.config)
        self.assertTrue(self.config.read_bytes().endswith(other))
        (self.root / "spec.md").unlink()
        self.assertEqual(remove("old", config=self.config), "old")
        self.assertTrue(self.config.read_bytes().endswith(other))
        for comment in ("# header", "# heading", "# nested", "# end"):
            self.assertIn(comment, self.config.read_text())
        self.assertEqual([e.id for e in self.edges()], ["new"])
        self.assertTrue((self.root / "test.py").exists())

    def test_remove_last_then_create_with_comments(self):
        self.config.write_text("# notes\n" + self.config.read_text())
        remove("old", config=self.config)
        self.assertEqual(self.edges(), [])
        self.assertIn("# notes", self.config.read_text())
        create(*self.args, id="restored", config=self.config)
        self.assertEqual(self.edges()[0].id, "restored")
        self.assertIn("# notes", self.config.read_text())

    def test_failures_are_non_destructive(self):
        original = self.config.read_bytes()
        for opts in ({}, {"source": "../spec.md"}, {"check": "spec.md"},
                     {"target": "app.py::py=missing"}, {"watch": "spec.md"}, {"watch": 1},
                     {"check": "app.py::md=script.py"}, {"watch": ["gone"]}):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                update("old", config=self.config, **opts)
            self.assertEqual(self.config.read_bytes(), original)
        with self.assertRaisesRegex(ValueError, "未找到"):
            remove("other", config=self.config)
        self.assertEqual(self.config.read_bytes(), original)
        self.config.write_bytes(original * 2)
        with self.assertRaisesRegex(ValueError, "重复"):
            remove("old", config=self.config)
        self.assertEqual(self.config.read_bytes(), original * 2)

    def test_multiline_literals_are_not_headers(self):
        original = self.config.read_text().replace('"old"', '"""line1\n[[edges]]\n# literal"""')
        self.config.write_text(original)
        create(*self.args, id="second", config=self.config)
        update("second", source="spec.md", config=self.config)
        self.assertTrue(self.config.read_text().startswith(original))
        remove("line1\n[[edges]]\n# literal", config=self.config)
        self.assertEqual([e.id for e in self.edges()], ["second"])

    def test_inline_array_rejected_without_rewrite(self):
        original = ('edges = [{id="old", probe="python-check", source="spec.md", '
                    'target="app.py", check="test.py"}]')
        self.config.write_text(original)
        with self.assertRaisesRegex(ValueError, "edges"):
            remove("old", config=self.config)
        self.assertEqual(self.config.read_text(), original)

    def test_template_removal_preserves_other_nested_checks(self):
        self.config.write_bytes((Path(__file__).parents[1] / "relations.toml").read_bytes())
        before = self.edges()
        with self.assertRaisesRegex(ValueError, "python-check"):
            update(before[0].id, check="test.py", config=self.config)
        remove(before[0].id, config=self.config)
        self.assertEqual(self.edges(), before[1:])

    def test_staged_removal_requires_review(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

        git("init", "-q")
        git("add", ".")
        git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "before")
        remove("old", config=self.config)
        git("add", "relations.toml")
        with tempfile.TemporaryDirectory() as dest:
            self.assertIn("old", prepare(self.root, Path(dest)).reviews)
