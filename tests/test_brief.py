from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from relcheck.report import output, render_brief, summarize


def report(*rows, **extra):
    data = {"results": list(rows), "reviews": {}, **extra}
    data["exit_code"] = summarize(data)
    return data


def row(status, name, **extra):
    return {"status": status, "id": name, "reasons": ["文件改动 demo.py"],
            "issues": [], "checks": [], "rerun": "relcheck verify --staged", **extra}


class BriefTests(unittest.TestCase):
    def test_only_summary_for_success(self):
        text = render_brief(report(row("pass", "private-id")))
        self.assertNotIn("private-id", text)
        self.assertIn("通过 1", text)
        self.assertIn("退出码 0", text)
        self.assertEqual(len(text.splitlines()), 1)

    def test_failure_shows_first_mismatch_and_one_shared_rerun(self):
        check = {"status": "fail", "expected": 1,
                 "modified": {"value": "Weekly Report", "marker_count": 0}}
        template = row("fail", "title", checks=[check], marker="MARK",
                       issues=[{"message": "标题未出现标记"}])
        script = row("fail", "pages", command={"returncode": 1,
                     "stdout": "预期 A，实际 B\n" + "more" * 400})
        text = render_brief(report(row("pass", "omit"), template, script))
        for evidence in ["[失败] title", "文件改动 demo.py", "标题未出现标记", "预期标记 1",
                         "Weekly Report", "[失败] pages", "预期 A，实际 B", "退出码 1"]:
            self.assertIn(evidence, text)
        self.assertEqual(text.count("relcheck verify --staged"), 1)
        self.assertNotIn("omit", text)
        self.assertNotIn("more" * 100, text)

    def test_reviews_errors_and_no_selection_are_distinct(self):
        text = render_brief(report(row("review", "guard"), reviews={"guard": "移除场景"}))
        self.assertIn("[待复核] guard", text)
        self.assertIn("移除场景", text)
        self.assertIn("退出码 1", text)
        self.assertIn("没有需要运行的关系", render_brief(report()))
        error = render_brief(report(error="无效清单"))
        self.assertIn("[运行错误] 无效清单", error)
        self.assertIn("退出码 2", error)
        self.assertNotIn("没有需要运行", error)

    def test_full_json_is_preserved_in_both_modes(self):
        data = report(row("pass", "internal", elapsed_ms=32, evidence=["ok"]))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            out = io.StringIO()
            with redirect_stdout(out):
                output(data, path, brief=True)
            self.assertEqual(out.getvalue().strip(), render_brief(data))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), data)
        out = io.StringIO()
        with redirect_stdout(out):
            output(data, "-", brief=True)
        self.assertEqual(json.loads(out.getvalue()), data)
