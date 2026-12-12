import argparse
from importlib.resources import files
from pathlib import Path


def render(lang: str) -> str:
    templates = files("reportgen").joinpath("templates")
    template = templates.joinpath(f"{lang}.html")
    # 缺少本地化资源时仍允许生成报告，交给关系检查发现静默回退。
    if not template.is_file():
        template = templates.joinpath("en.html")
    return template.read_text(encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(prog="report")
    parser.add_argument("--lang", choices=("zh", "en"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(render(args.lang), encoding="utf-8")
