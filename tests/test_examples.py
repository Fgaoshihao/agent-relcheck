"""用真实 wheel 和安装后的普通命令验收实施方案第三节的六个样例。"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from demo.cases import apply_case


ROOT = Path(__file__).resolve().parents[1]
ZH = "zh-template-to-zh-title"
EN = "en-template-to-en-title"

# 样例、普通命令的实际标题 (zh, en)、包内有中文模板、扰动后标题命中数、应通过。
# 固定标题独立于关系清单，防止错误路由或回退恰好满足修改过的预期。
EXAMPLES = [
    ("healthy", ("周报", "Weekly Report"), True, (1, 0), True),
    ("missing-package", ("Weekly Report", "Weekly Report"), False, (0, 0), False),
    ("wrong-route", ("Weekly Report", "Weekly Report"), True, (0, 0), False),
    ("shared-template", ("周报", "周报"), True, (1, 1), False),
    ("body-only", ("默认标题", "Weekly Report"), True, (0, 0), False),
    ("renamed-title", ("项目周报", "Weekly Report"), True, (1, 0), True),
]


class ExampleTests(unittest.TestCase):
    def test_installed_report(self):
        for name, titles, packaged, counts, passes in EXAMPLES:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                for folder in ("demo", "relcheck", "examples"):
                    shutil.copytree(ROOT / folder, root / folder, ignore=shutil.ignore_patterns(
                        "__pycache__", "build", "dist", "*.egg-info"
                    ))
                shutil.copyfile(ROOT / "relations.toml", root / "relations.toml")
                apply_case(root, name)

                command = [sys.executable, "-m", "relcheck", "verify"]
                if name != "healthy":
                    command += ["--edge", ZH]
                run = subprocess.run(command + ["--json"], cwd=root, capture_output=True,
                                     encoding="utf-8", timeout=120)
                self.assertEqual(run.returncode, 0 if passes else 1, run.stderr + run.stdout)
                rows = {r["id"]: r for r in json.loads(run.stdout)["results"]}
                self.assertEqual(set(rows), {ZH, EN, "page-number"} if name == "healthy" else {ZH})
                if name == "healthy":
                    self.assertEqual(rows[EN]["status"], "pass")
                    self.assertEqual(rows["page-number"]["dependencies"][0]["path"], ["read_page", "FIRST"])

                edge = rows[ZH]
                checks = edge["checks"]
                self.assertEqual(tuple(c["baseline"]["value"] for c in checks), titles)
                self.assertEqual(tuple(c["baseline"]["marker_count"] for c in checks), (0, 0))
                self.assertEqual(tuple(c["modified"]["marker_count"] for c in checks), counts)
                for variant in ("baseline", "modified"):
                    self.assertIs(edge["wheel"][variant], packaged)
                self.assertEqual(edge["status"], "pass" if passes else "fail")
                if not passes:
                    issue = {"missing-package": "wheel_missing", "wrong-route": "count_mismatch",
                             "shared-template": "leak", "body-only": "wrong_field"}[name]
                    self.assertIn(issue, [item["kind"] for item in edge["issues"]])
