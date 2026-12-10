"""Verify each caller against the same two-page PDF contract."""
import argparse
from io import BytesIO
import json
from pathlib import Path
import sys

from pypdf import PdfReader

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DEMO = Path(__file__).resolve().parent
EXPECTED = {"2": "Contents"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("caller", choices=["preview", "export"])
    caller = parser.parse_args().caller
    pdf = DEMO / "two-pages.pdf"
    if caller == "preview":
        from demo.preview import preview

        title = preview(pdf, 2)
    else:
        from demo.export import export

        output = BytesIO()
        export(pdf, 2, output)
        title = PdfReader(output).pages[0].extract_text().strip()
    print(json.dumps({"expected": EXPECTED, "actual": {"2": title}}))


if __name__ == "__main__":
    main()
