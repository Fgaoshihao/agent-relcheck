"""Compare default retention periods. This check does not interpret exceptions."""
import json
from pathlib import Path
import re


def days(filename, pattern):
    lines = Path(filename).read_text(encoding="utf-8").splitlines()
    matches = re.findall(pattern, lines[1] if len(lines) > 1 else "")
    if len(matches) != 1:
        print(json.dumps({"message": f"无法从 {filename} 第 2 行确定唯一的保留天数"}))
        raise SystemExit(2)
    return int(matches[0])


if __name__ == "__main__":
    zh = days("zh.md", r"默认保留\s*(\d+)\s*天")
    en = days("en.md", r"kept for (\d+) days by default")
    if zh != en:
        print(json.dumps({"expected": zh, "actual": en, "message": "保留天数不一致"}))
        raise SystemExit(1)
