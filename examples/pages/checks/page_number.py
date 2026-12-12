"""Check consecutive page numbers against distinct, independently chosen contents."""

import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pages import read_page


section = json.load(sys.stdin)["source"]["text"]
matches = re.findall(r"第一页的页码为 `(\d+)`", section)
if len(matches) != 1:
    print("请复核文档，页码约定中应有唯一的第一页编号。")
    sys.exit(3)

first = int(matches[0])
failed = False
for number, expected in enumerate(("A", "B", "C"), start=first):
    try:
        actual = read_page(["A", "B", "C"], number)
    except IndexError:
        actual = "越界"
    print(f"read_page({number}) 预期 {expected}，实际 {actual}")
    failed |= actual != expected
sys.exit(1 if failed else 0)
