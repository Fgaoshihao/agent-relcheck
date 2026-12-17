"""Offline action protocol for the WTForms benchmark. No pilot or model imports."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re
from typing import Optional


def _unique_fields(pairs):
    fields = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError(f"Duplicate JSON key {name!a}. Use each key exactly once.")
        fields[name] = value
    return fields


def _strings(obj, fields, label):
    if not isinstance(obj, dict) or set(obj) != set(fields):
        raise ValueError(f"{label} requires exactly these keys: {', '.join(fields)}.")
    for field, value in obj.items():
        if not isinstance(value, str):
            raise ValueError(f"{label}.{field} must be a JSON string.")
        value.encode("utf-8")


def _path(name, *, reading=False):
    if (not isinstance(name, str)
            or not (name.startswith("src/wtforms/") or reading and name.startswith("tests/"))
            or not name.endswith(".py") or not name.isprintable()
            or "\\" in name or ":" in name
            or any(not part or part.startswith(".") for part in name.split("/"))):
        allowed = "src/wtforms/ or tests/" if reading else "src/wtforms/"
        raise ValueError(f"Use a relative .py file under {allowed} without path aliases.")


def _edits(items):
    if not isinstance(items, list) or not items:
        raise ValueError('Use {"edits":[{"path":"src/wtforms/file.py","old":"...","new":"..."}]}.')
    for i, edit in enumerate(items, 1):
        _strings(edit, ("path", "old", "new"), f"Edit {i}")
        _path(edit["path"])
        if edit["old"] == edit["new"]:
            raise ValueError(f"Edit {i} has identical old and new text. Change new or omit this edit.")


def _done(action, require_relation):
    if (action["done"] is not True or set(action) - {"done", "summary", "relation"}
            or not isinstance(action.get("summary"), str) or not action["summary"].strip()):
        raise ValueError('To finish use {"done":true,"summary":"one sentence"} with no read or edits.')
    action["summary"].encode("utf-8")
    if "relation" not in action:
        if require_relation:
            raise ValueError('On done include "relation" with "from", "to" and "rule".')
        return
    if require_relation is False:
        raise ValueError("Omit relation in this phase.")
    relation = action["relation"]
    _strings(relation, ("from", "to", "rule"), "relation")
    if not relation["rule"].strip() or relation["from"] == relation["to"]:
        raise ValueError("Give a nonempty rule and two distinct source sections.")
    for ref in (relation["from"], relation["to"]):
        path, _, section = ref.partition(":")
        _path(path)
        if not re.fullmatch(r":\w+(?:\.\w+)*|\d+(?:-\d+)?", section):
            raise ValueError("Use source references such as src/wtforms/file.py::Class.method or file.py:10-20.")


def parse_action(answer: str, *, require_relation: Optional[bool] = None) -> tuple[dict, bool]:
    """Return (action, repaired). None permits either done schema for offline audits."""
    if not isinstance(answer, str):
        raise ValueError("Expected JSON text.")
    text = answer.strip(" \t\r\n")
    if text.startswith("```"):
        fence = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```", text, re.I | re.S)
        if not fence:
            raise ValueError("Return only one JSON object, without surrounding commentary.")
        text = fence[1].strip(" \t\r\n")
    try:
        action, end = json.JSONDecoder(object_pairs_hook=_unique_fields).raw_decode(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Invalid JSON at line {exc.lineno}, column {exc.colno} ({exc.msg}). "
            r'Use double-quoted fields, escape embedded quotes as \" and newlines as \n.'
        ) from exc
    except RecursionError as exc:
        raise ValueError("Too deeply nested. Use one JSON action.") from exc
    if not isinstance(action, dict):
        raise ValueError("Return a single JSON object.")
    # Only this exact extra suffix after a fully decoded edits object was seen in the pilot.
    # Never trim or reinterpret the contents of an old/new string.
    batch = set(action) in ({"edits"}, {"edits", "finish"})
    repaired = text[end:] == '"}' and batch
    if end != len(text) and not repaired:
        raise ValueError(f"Unexpected text at offset {end}. Stop after the first JSON object.")
    if set(action) == {"read"}:
        names = action["read"]
        if not isinstance(names, list) or not 1 <= len(names) <= 4:
            raise ValueError('Use {"read":["src/wtforms/file.py"]} with one to four paths.')
        for name in names:
            _path(name, reading=True)
    elif batch:
        if "finish" in action and (action["finish"] is not True or require_relation):
            raise ValueError("Use finish=true only with a final edit batch in the current protocol.")
        _edits(action["edits"])
    elif "done" in action:
        _done(action, require_relation)
    else:
        raise ValueError("Use exactly one action: read, edits, or done. Omit extra keys.")
    return action, repaired


def apply_edits(root: Path, edits: list[dict]) -> dict[str, str | None]:
    """Preflight the entire sequential batch before writing any source file."""
    _edits(edits)
    original = {}
    pending = {}
    for item in edits:
        name, old, new = item["path"], item["old"], item["new"]
        if name not in pending:
            target = root
            for part in name.split("/"):
                target = target / part
                if target.is_symlink():
                    raise ValueError(f"{name}: symlinks are not permitted.")
            if not target.parent.is_dir():
                raise ValueError(f"{name}: choose an existing source directory.")
            if target.exists():
                if not target.is_file() or target.stat().st_nlink != 1:
                    raise ValueError(f"{name}: choose a regular, unlinked source file.")
                original[name] = target.read_bytes().decode("utf-8")
                pending[name] = original[name]
        if not old:
            if name in pending:
                raise ValueError(f"{name}: empty old only creates a new file.")
            pending[name] = new
            continue
        text = pending.get(name, "")
        start = text.find(old)
        if start < 0 or text.find(old, start + 1) >= 0:
            count = "no" if start < 0 else "multiple"
            raise ValueError(
                f"{name}: {old[:90]!r} has {count} matches. Read the file and supply one unique exact match."
            )
        pending[name] = text.replace(old, new, 1)

    changed = {k: v for k, v in pending.items() if original.get(k) != v}
    if not changed:
        raise ValueError("The edits cancel each other. Submit a batch that changes the source.")
    for name, text in changed.items():
        ast.parse(text, filename=name)
    for name, text in changed.items():
        (root / name).write_bytes(text.encode("utf-8"))
    return {name: original.get(name) for name in changed}
