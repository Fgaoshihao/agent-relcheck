"""Run a Python check script so that a crash is not mistaken for a failed check.

Usage: python _run_check.py <script> [args...]. The script's own exit code is kept
(0 pass, 1 fail, 2 error, 3 needs review). An uncaught exception would normally exit 1,
which means "the relationship does not hold", so it is turned into exit 2 (error) here.
"""
import runpy
import sys
import traceback
from pathlib import Path

if __name__ == "__main__":
    sys.argv = sys.argv[1:]
    sys.path[0] = str(Path(sys.argv[0]).resolve().parent)
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    except Exception:
        traceback.print_exc()
        sys.exit(2)
