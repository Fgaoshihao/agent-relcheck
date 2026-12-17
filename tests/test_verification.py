import contextlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from relcheck import create
from relcheck.__main__ import main
from relcheck.config import parse_config
from relcheck.probe import html_title, verify


ROOT = Path(__file__).resolve().parents[1]
CONFIG = (ROOT / "relations.toml").read_text(encoding="utf-8")


class ConfigTests(unittest.TestCase):
    def test_removed_commands_are_rejected_before_execution(self):
        for name in ("plan", "record", "calibrate"):
            with self.subTest(name=name), contextlib.redirect_stderr(io.StringIO()) as errors:
                with self.assertRaises(SystemExit) as caught:
                    main([name])
                self.assertEqual(caught.exception.code, 2)
                self.assertIn("invalid choice", errors.getvalue())

    def test_config_errors(self):
        for source, message in [
            ("[", "TOML"), ("[[edges]]", "id"), (CONFIG + CONFIG, "重复"),
            (CONFIG.replace('marker_count = 1', 'marker_count = true'), "marker_count"),
            (CONFIG.replace("installed-text-marker", "shell"), "probe"),
            (CONFIG.replace('artifact = "out.html"', 'artifact = "../out"'), "artifact"),
            (CONFIG.replace("{marker}", "foo"), "replacement"),
            (CONFIG.replace('field = "html_title"', 'field = "body"'), "field"),
            (CONFIG.replace("watch =", "watches ="), "watches"),
            (CONFIG.replace("{python}", "/bin/sh"), "argv"),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                parse_config(source)

    def test_empty_config_fails_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp, "relations.toml")
            config.write_text("edges=[]", encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(["verify", "--config", str(config), "--json"]), 2)
            self.assertIn("没有任何关系", json.loads(output.getvalue())["error"])

    def test_html_field(self):
        self.assertEqual(html_title("<TITLE>A &amp; B</TITLE>body"), "A & B")
        for text in ["body", "<title>partial", "<title>1</title><title>2</title>"]:
            with self.assertRaises(ValueError):
                html_title(text)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.edge = parse_config(CONFIG)[0]
        self.source = self.root / self.edge.source
        self.source.parent.mkdir(parents=True)
        self.source.write_text(self.edge.anchor, encoding="utf-8")

    def test_invalid_anchor_never_builds_or_mutates_source(self):
        for text in ["other", self.edge.anchor * 2]:
            self.source.write_text(text, encoding="utf-8")
            result = verify(self.edge, self.root)
            self.assertEqual(result["status"], "review")
            self.assertEqual(result["builds"], {})
            self.assertEqual(self.source.read_text(encoding="utf-8"), text)

    def test_missing_output_missing_title_and_command_failure(self):
        # Exercise the real process and isolated output dirs without rebuilding a wheel.
        def install(folder, member, log):
            installed = folder / "installed"
            installed.mkdir()
            (installed / "reportgen.py").write_text(code, encoding="utf-8")
            return True

        for code, reason in [
            ("raise SystemExit(7)", "退出码 7"),
            ("pass", "找不到产物"),
            ("open('out.html', 'w').write('no title')", "<title>"),
        ]:
            with self.subTest(reason=reason), patch("relcheck.probe._install", install):
                result = verify(self.edge, self.root)
                self.assertEqual(result["status"], "error")
                self.assertIn(reason, result["issues"][0]["message"])

    def test_script_registration_and_isolation(self):
        check = self.root / "compare.py"
        config = self.root / "relations.toml"
        check.write_text("open('side-effect', 'w').close()\nraise SystemExit(1)", encoding="utf-8")
        target = self.root / "target.txt"
        target.touch()
        spec = (self.edge.source, target.name, check.name)
        name = create(*spec, config=config)
        old = config.read_bytes()
        with self.assertRaisesRegex(ValueError, "重复"):
            create(*spec, config=config)
        self.assertEqual(config.read_bytes(), old)
        script = parse_config(old.decode())[0]
        self.assertEqual(script.id, name)
        self.assertEqual(verify(script, self.root)["status"], "fail")
        self.assertFalse((self.root / "side-effect").exists())
        check.unlink()
        self.assertEqual(verify(script, self.root)["status"], "error")

    def test_page_check_catches_wrong_pages(self):
        shutil.copytree(ROOT / "examples/pages", self.root, dirs_exist_ok=True)
        edge = parse_config((self.root / "relations.toml").read_text(encoding="utf-8"))[0]
        pages = self.root / "pages.py"
        original = pages.read_text(encoding="utf-8")
        for index in ("number", "0", "(number - FIRST) % 2"):
            with self.subTest(index=index):
                pages.write_text(original.replace("pages[number - FIRST]", f"pages[{index}]"),
                                 encoding="utf-8")
                self.assertEqual(verify(edge, self.root)["status"], "fail")

    def test_page_semantics(self):
        shutil.copytree(ROOT / "examples/pages", self.root, dirs_exist_ok=True)
        edge = parse_config((self.root / "relations.toml").read_text(encoding="utf-8"))[0]
        self.assertEqual(verify(edge, self.root)["status"], "pass")
        doc = self.root / "README.md"
        original = doc.read_text(encoding="utf-8")
        doc.write_text(original.replace("`1`", "`0`"), encoding="utf-8")
        failure = verify(edge, self.root)
        self.assertEqual(failure["status"], "fail")
        self.assertIn("read_page(0) 预期 A，实际 C", failure["command"]["stdout"])
        for text in [original * 2, original.replace("{#page-number}", "")]:
            doc.write_text(text, encoding="utf-8")
            self.assertEqual(verify(edge, self.root)["status"], "review")
