"""Run the offline bilingual documentation demo with python -m examples.bilingual.demo."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import relcheck


def demo(root):
    # Keep Git, hooks and event logs independent of the invoking repository.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "RELCHECK_"))}
    env.update(PYTHONPATH=str(Path(relcheck.__file__).resolve().parent.parent),
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    subprocess.run(["git", "init", "-q", "--template="], cwd=root, env=env, check=True)
    shutil.copyfile(Path(__file__).with_name("days.py"), root / "days.py")

    def run(*args, code=0, expect=()):
        print("$ relcheck", *args)
        result = subprocess.run([sys.executable, "-B", "-m", "relcheck", *args],
                                cwd=root, env=env, stdout=subprocess.PIPE, encoding="utf-8")
        print(result.stdout, end="")
        if result.returncode != code or any(text not in result.stdout for text in expect):
            raise RuntimeError(f"演示结果与预期不符，退出码 {result.returncode}")

    def zh(days, contact="请发邮件。", exception=""):
        text = f"# 备份说明\n默认保留 {days} 天{exception}。\n\n## 联系我们\n{contact}\n"
        (root / "zh.md").write_text(text, encoding="utf-8")

    def en(days):
        text = f"# Backup guide\nBackups are kept for {days} days by default.\n\n## Contact\nEmail us.\n"
        (root / "en.md").write_text(text, encoding="utf-8")

    print("1. 两份文档都写明默认保留 7 天。")
    zh(7)
    en(7)
    run("init", "--no-hook", "--no-discover", "--no-llm")
    run("create", "zh.md:2", "en.md:2", "days.py", "--type", "executable")
    run("check", expect=("PASS graph:e1",))

    print("\n2. 中文改为 30 天，英文仍为 7 天。这里预期检查失败。")
    zh(30)
    run("check", code=1, expect=("FAIL e1", "保留天数不一致"))

    print("\n3. 英文同步为 30 天，随后登记一条需要人工复核的问题。")
    en(30)
    run("check", expect=("PASS graph:e1",))
    question = "两种语言里，备份的适用范围和例外条件是否仍然一致？"
    run("create", "zh.md:2", "en.md:2", question, "--type", "review")

    print("\n4. 只改第 5 行的联系方式，第 2 行的约定没有变化。")
    zh(30, "请来电。")
    run("check", expect=("0 of 2 triggered", "zh.md:5"))

    print("\n5. 中文新增“免费版除外”。天数仍然相同，适用范围需要人工确认。")
    zh(30, "请来电。", "，免费版除外")
    run("check", expect=("PASS graph:e1", "REVIEW graph:e2 (no verdict)", question))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    with TemporaryDirectory(prefix="relcheck-bilingual-") as tmp:
        demo(Path(tmp))
