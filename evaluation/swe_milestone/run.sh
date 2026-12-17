#!/bin/sh
# Keep benchmark data and logs outside both the RelCheck tree and agent submissions.
set -eu
cd "$(dirname "$0")/../.."
cache=${RELCHECK_MILESTONE_HOME:-"$PWD/../.relcheck-milestone"}
mkdir -p "$cache"
cache=$(cd "$cache" && pwd)
harness="$cache/SWE-Milestone"
data="$cache/SWE-Milestone-data"
venv="$cache/venv"
if [ ! -x "$venv/bin/python" ]; then
    for python in "${PYTHON:-python3}" python3.12 python3.11 python3.10 \
        "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"; do
        if "$python" -c 'import sys; assert sys.version_info >= (3, 10)' 2>/dev/null; then
            "$python" -m venv "$venv"
            break
        fi
    done
fi
if [ ! -x "$venv/bin/python" ]; then
    echo '需要 Python 3.10 或更高版本，可用 PYTHON 指定解释器。' >&2
    exit 2
fi
export PATH="$venv/bin:$PATH"
if ! "$venv/bin/python" -c 'import yaml, pathspec' 2>/dev/null || [ ! -x "$venv/bin/ast-grep" ]; then
    "$venv/bin/python" -m pip install --disable-pip-version-check -q 'PyYAML>=6' 'pathspec>=0.12' 'ast-grep-cli>=0.26'
fi
if ! git -C "$harness" rev-parse --verify HEAD >/dev/null 2>&1 || [ ! -d "$harness/.git" ]; then
    git init -q "$harness"
    git -C "$harness" fetch --depth 1 https://github.com/DeepCommit-ai/SWE-Milestone.git \
        17a8f1593e172e26b36cea15e2b30fb9536c93f5
    git -C "$harness" checkout -q --detach FETCH_HEAD
fi
if [ ! -d "$data/.git" ]; then
    git clone --depth 1 --branch v1.0.2 https://huggingface.co/datasets/DeepCommit-ai/SWE-Milestone-data "$data"
fi
exec "$venv/bin/python" -m evaluation.swe_milestone --harness "$harness" --data-root "$data" "$@"
