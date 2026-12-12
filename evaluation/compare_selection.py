"""Replay edits on one Git baseline, comparing trigger granularity with the same check."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from relcheck.probe import verify
from relcheck.report import LABELS
from relcheck.staged import prepare


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/pages"
STRATEGIES = ("整文件", "纯片段", "片段加代码文件监视", "片段加自动依赖")


def compare():
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "pages"
        shutil.copytree(EXAMPLE, root)

        def git(*args):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

        # Same selectors and assertions. Compare explicit watches with inferred dependencies.
        manifest = root / "relations.toml"
        edge = manifest.read_text(encoding="utf-8")
        whole = edge.replace('id = "page-number"', 'id = "whole"')
        mixed = edge.replace('id = "page-number"', 'id = "mixed"')
        manifest.write_text(edge + "\n" + whole + 'watch = ["README.md", "pages.py"]\n'
                            + "\n" + mixed + 'watch = ["pages.py"]\n', encoding="utf-8")
        doc = (root / "README.md").read_text(encoding="utf-8")
        code = (root / "pages.py").read_text(encoding="utf-8")
        git("init", "-q")
        git("add", ".")
        git("-c", "user.name=relcheck", "-c", "user.email=test@example.invalid",
            "-c", "core.hooksPath=.disabled", "-c", "commit.gpgsign=false", "commit", "-qm", "base")

        cases = [
            ("无关小节", doc.replace("顶部", "底部"), code),
            ("无关函数", doc, code.replace('"top"', '"bottom"')),
            ("改标题保留 ID", doc.replace("页码约定", "新约定"), code),
            ("文档改为从 0 开始", doc.replace("`1`", "`0`"), code),
            ("函数偏移错误", doc, code.replace("number - FIRST", "number")),
            ("拆分后 ID 重复", doc.replace("## 界面", "## 界面 {#page-number}"), code),
            ("约定移至同级小节", doc.replace("第一页", "## 新节\n第一页"), code),
            ("只改全局常量", doc, code.replace("FIRST = 1", "FIRST = 0")),
        ]
        rows = []
        for name, new_doc, new_code in cases:
            if (new_doc, new_code) == (doc, code):
                raise ValueError(f"样例 {name} 未产生改动，请检查演示文件")
            (root / "README.md").write_text(new_doc, encoding="utf-8")
            (root / "pages.py").write_text(new_code, encoding="utf-8")
            git("add", ".")
            with TemporaryDirectory() as dest:
                selection = prepare(root, Path(dest), infer_dependencies=False)
                result = {e.id: verify(e, selection.root)["status"] for e in selection.edges}
            # Replay the same index with the default strategy and no extra file watch.
            with TemporaryDirectory() as dest:
                selection = prepare(root, Path(dest))
                inferred = next((verify(e, selection.root)["status"] for e in selection.edges
                                 if e.id == "page-number"), "skip")
            rows.append((name, result["whole"], result.get("page-number", "skip"),
                         result.get("mixed", "skip"), inferred))
        return rows


if __name__ == "__main__":
    labels = dict(LABELS, skip="跳过")
    print("改动", *STRATEGIES, sep="\t")
    rows = compare()
    for case, *outcomes in rows:
        print(case, *(labels[status] for status in outcomes), sep="\t")
    for i, name in enumerate(STRATEGIES, 1):
        runs = sum(row[i] != "skip" for row in rows)
        missed = sum(row[1] != "pass" and row[i] == "skip" for row in rows)
        print(f"{name}运行 {runs} 次，跳过的异常 {missed}")
