"""An explicit exit 1 means a failed assertion. A script crash is an execution error."""

from pathlib import Path
import runpy
import sys
import traceback


if __name__ == "__main__":
    sys.argv = sys.argv[1:]
    sys.path[0] = str(Path(sys.argv[0]).resolve().parent)
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    except Exception:
        traceback.print_exc()
        sys.exit(2)
