"""生成独立演示目录，例如 python3 demo/cases.py wrong-route /tmp/relcheck-bad。"""

import argparse
import shutil
from pathlib import Path

CASES = ("healthy", "missing-package", "wrong-route", "shared-template", "body-only", "renamed-title")


def _replace(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise ValueError(f"{path} 中应恰好有一处 {old!r}，请使用未修改的演示项目")
    path.write_text(text.replace(old, new), encoding="utf-8")


def apply_case(root: Path, name: str) -> None:
    """在指定的全新项目副本中应用单个样例。"""
    demo = Path(root) / "demo"
    package = demo / "src/reportgen"
    cli = package / "cli.py"
    if name == "missing-package":
        _replace(demo / "setup.cfg", "    templates/zh.html\n", "")
    elif name in ("wrong-route", "shared-template"):
        lang = "en" if name == "wrong-route" else "zh"
        _replace(cli, 'f"{lang}.html"', f'"{lang}.html"')
    elif name == "body-only":
        _replace(cli, '    return template.read_text(encoding="utf-8")', '''    html = template.read_text(encoding="utf-8")
    if lang == "zh":
        title = html.split("<title>")[1].split("</title>")[0]
        return f"<html><head><title>默认标题</title></head><body>{title}</body></html>"
    return html''')
    elif name == "renamed-title":
        for path in (package / "templates/zh.html", Path(root) / "relations.toml"):
            _replace(path, "<title>周报</title>", "<title>项目周报</title>")
    elif name != "healthy":
        raise ValueError(f"未知样例 {name!r}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    parser.add_argument("destination", type=Path, help="项目外尚不存在的目录")
    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1]
    dest = args.destination.resolve()
    if dest.is_relative_to(source) or dest.exists():
        parser.error("目标必须是项目外尚不存在的目录")
    shutil.copytree(source, dest, ignore=shutil.ignore_patterns(
        ".git", ".venv", "__pycache__", "*.egg-info", "build", "dist"
    ))
    apply_case(dest, args.case)
    print(dest)


if __name__ == "__main__":
    main()
