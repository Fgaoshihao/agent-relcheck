"""Surface a saved design question to the current reviewer. Never execute the note."""
from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path
from typing import Callable

from relcheck.checks.shared_output import shared_output_notes
from relcheck.model import Action, CheckType, Edge, Graph, Result, Section, Status


def _location(section: Section) -> str:
    symbol = "::" + section.symbol.split("::", 1)[-1] if section.symbol else ""
    first, last = section.lines
    return f"{section.file}{symbol}:{first}-{last}"


def _functions(tree):
    """Collect module functions and methods without importing project code."""
    functions = {}

    def collect(body, prefix=""):
        for node in body:
            if isinstance(node, ast.ClassDef):
                collect(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions[prefix + node.name] = node

    collect(tree.body)
    return functions


def review_outline(root: Path, graph: Graph) -> list[str]:
    """A bounded navigation aid for reviewed files only. Never import project code."""
    ids = {sid for e in graph.edges if e.check.type is CheckType.REVIEW for sid in e.section_ids}
    files = dict.fromkeys(s.file for s in graph.sections if s.id in ids and s.file.endswith(".py"))
    root = root.resolve()
    remaining = 1800
    rows = []
    for index, name in enumerate(files):
        if index >= 3:
            rows.append("… more files")
            break
        path = root / name
        try:
            if (Path(name).is_absolute() or ".." in Path(name).parts
                    or path.resolve() != path or not path.is_file() or path.stat().st_size > 262144):
                continue
            functions = _functions(ast.parse(path.read_text(encoding="utf-8")))
        except (OSError, SyntaxError, ValueError, RecursionError, RuntimeError):
            continue
        if not functions:
            continue
        row = f"{name}  "
        if len(row) > remaining:
            return rows + ["…"]
        remaining -= len(row)
        for symbol, fn in functions.items():
            start = min([fn.lineno] + [d.lineno for d in fn.decorator_list])
            entry = f"{symbol}:{start}-{fn.end_lineno} "
            if len(entry) > remaining:
                return rows + [row + "…"]
            row += entry
            remaining -= len(entry)
        rows.append(row.rstrip())
    return rows


def _calls(function):
    # A single chained call counts once. Repeated boilerplate also counts once.
    calls = set()
    todo = list(function.body)
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, (ast.Expr, ast.Assign, ast.AnnAssign, ast.Return)):
            value = node.value
            if isinstance(value, ast.Call) and (value.args or value.keywords):
                calls.add(ast.dump(value))
        elif not isinstance(node, ast.expr):
            todo.extend(ast.iter_child_nodes(node))
    return calls


def _body(function):
    """Walk only the current function's scope, in source order."""
    todo = list(reversed(function.body))
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        yield node
        todo.extend(reversed(list(ast.iter_child_nodes(node))))


def _unwrap(node):
    # e.g. join(format(x.name) for x in rows)
    while isinstance(node, ast.Call) and len(node.args) == 1 and not node.keywords:
        node = node.args[0]
    return node


def _selections(function):
    """Match a named output and projected field, following one filtered local."""
    filtered, outputs = {}, {}
    for node in _body(function):
        if (not isinstance(node, ast.Assign) or len(node.targets) != 1
                or not isinstance(node.targets[0], ast.Name)):
            continue
        dest = node.targets[0].id
        expr = _unwrap(node.value)
        prior = filtered.pop(dest, None)
        if (not isinstance(expr, (ast.ListComp, ast.SetComp, ast.GeneratorExp))
                or len(expr.generators) != 1):
            continue
        gen = expr.generators[0]
        if not isinstance(gen.target, ast.Name):
            continue
        guard = gen.ifs[0] if gen.ifs else None
        if isinstance(expr.elt, ast.Name) and expr.elt.id == gen.target.id and guard:
            filtered[dest] = guard
        if not guard and isinstance(gen.iter, ast.Name):
            guard = prior if gen.iter.id == dest else filtered.get(gen.iter.id)
        value = _unwrap(expr.elt)
        if not isinstance(value, (ast.Attribute, ast.Subscript)) or not isinstance(value.value, ast.Name):
            continue
        if value.value.id != gen.target.id:
            continue
        if isinstance(value, ast.Subscript) and not isinstance(value.slice, ast.Constant):
            continue
        field = value.attr if isinstance(value, ast.Attribute) else value.slice.value
        key = (dest, type(value), field)
        # A second branch may already implement the filter. Prefer silence.
        outputs[key] = (guard, node.lineno) if key not in outputs else None
    return outputs


def _guard_key(test):
    # Ignore the loop variable in simple field comparisons after a refactor.
    if isinstance(test, ast.Compare) and isinstance(test.left, (ast.Attribute, ast.Subscript)):
        left = test.left
        field = left.attr if isinstance(left, ast.Attribute) else ast.dump(left.slice)
        return type(left), field, tuple(map(type, test.ops)), tuple(map(ast.dump, test.comparators))
    return ast.dump(test)


def _guard_label(guard):
    """Show a short comparison, withholding arbitrary literal data."""
    if isinstance(guard, ast.Compare) and len(guard.ops) == 1:
        for node in ast.walk(guard):
            if isinstance(node, ast.Constant) and type(node.value) is int and 0 <= node.value < 100:
                continue
            if not isinstance(node, (ast.Compare, ast.cmpop, ast.Name, ast.Load, ast.Attribute, ast.Subscript)):
                break
        else:
            text = ast.unparse(guard)
            if len(text) <= 64:
                return text
    return f"filter at old line {guard.lineno}"


def _filter_note(before, after, helpers, cache):
    """Find evidence to inspect, never claim equivalent inputs or a broken invariant."""
    nodes = list(_body(after))
    called = {n.func.id for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    candidates = sorted(called & helpers.keys())
    if not candidates:
        return None
    guards = {_guard_key(test) for n in nodes if isinstance(n, ast.comprehension) for test in n.ifs}
    for key, old in _selections(before).items():
        if not old or not old[0] or _guard_key(old[0]) in guards:
            continue
        for name in candidates:
            if name not in cache:
                cache[name] = _selections(helpers[name])
            new = cache[name].get(key)
            if not new or new[0]:
                continue
            if max(len(before.name), len(name), len(key[0])) > 64:
                continue
            return (f"Possible filter loss: {before.name} used {_guard_label(old[0])} for {key[0]}. "
                    f"Check the input subset at {name}:{new[1]}.")
    return None


def review_path_notes(graph: Graph, old: dict[str, list[str]], current: Callable, *,
                      triggered: set[str], shown: set[str], limit: int,
                      changed: set[str], anchored: dict[str, str],
                      registrations: dict[str, list[str]]) -> list[str]:
    """Suggest reviewing new implementations without changing the graph or its verdicts."""
    edges = defaultdict(list)
    for edge in graph.edges:
        if edge.check.type is CheckType.REVIEW:
            for sid in edge.section_ids:
                edges[sid].append(edge)
    scopes = defaultdict(dict)
    for section in graph.sections:
        # A single file can have several registration times. Never fall back to
        # the earlier file baseline for a newly registered endpoint.
        anchor = anchored.get(section.id)
        comparable = anchor in registrations if anchor else section.file in old
        if (comparable and section.id in edges and section.symbol
                and section.file.endswith(".py") and section.change is not Action.DELETED):
            # A change at the other end does not remove this function from the
            # review's scope. Only the parallel-path heuristic needs a quiet edge.
            related = scopes[section.file, anchor].setdefault(section.symbol.split("::")[-1], [])
            related.extend(edge for edge in edges[section.id]
                           if edge.id not in triggered or section.id in changed)

    notes = []
    for (path, anchor), tracked in scopes.items():
        before = registrations[anchor] if anchor else old[path]
        after = current(path)
        if not before or not after or any(sum(map(len, lines)) + len(lines) > 262144
                                          for lines in (before, after)):
            continue
        try:
            old_tree = ast.parse("\n".join(before))
            new_tree = ast.parse("\n".join(after))
            original = _functions(old_tree)
            updated = _functions(new_tree)
            stable = tracked.keys() & original.keys() & updated.keys()
            for note in shared_output_notes(path, old_tree, new_tree, stable, limit):
                if note not in notes and len(notes) < limit:
                    notes.append(note)
            if len(notes) >= limit:
                return notes
            helpers = {name: fn for name, fn in updated.items() if name not in original}
            if not helpers:
                continue
            added = {name: _calls(fn) for name, fn in helpers.items() if name not in tracked}
            cache = {}
            for name, related in tracked.items():
                if not related or name not in stable:
                    continue
                if related[0].id in triggered:
                    note = _filter_note(original[name], updated[name], helpers, cache)
                    if note:
                        notes.append(f"{note} (graph:{related[0].id})")
                        if len(notes) >= limit:
                            return notes
                    continue
                calls = _calls(original[name])
                for other, candidate in added.items():
                    shared = len(calls & candidate)
                    if shared < 3:
                        continue
                    edge = related[0]
                    note = (f"Possible parallel path: {path}::{other}:{updated[other].lineno} shares "
                            f"{shared} distinct calls with {name}. Compare both against graph:{edge.id}.")
                    if edge.id not in shown:
                        question = " ".join(edge.check.spec.split())
                        if len(question) > 240:
                            question = question[:115] + " … " + question[-120:]
                        note += "\n  " + question
                        shown.add(edge.id)
                    notes.append(note)
                    if len(notes) >= limit:
                        return notes
        except (SyntaxError, ValueError, RecursionError):
            # A work in progress must not break ordinary incremental checks.
            continue
    return notes


def review(edge: Edge, graph: Graph, changed: set[str]) -> Result:
    sections = [graph.section(key) for key in edge.section_ids]
    if any(s is None for s in sections):
        return Result(edge.id, Status.ERROR, "edge points to a missing section")
    locations = [_location(s) for s in sections]
    updates = [loc for s, loc in zip(sections, locations) if s.id in changed]
    missing = [loc for s, loc in zip(sections, locations) if s.change is Action.DELETED]
    # Mark the location once, retaining full structured evidence in JSON.
    labels = [("missing: " if loc in missing else "changed: " if loc in updates else "") + loc
              for loc in locations]
    message = f"{labels[0]} -> {labels[1]}"
    message += "".join(f"  watch {label}" for label, loc in zip(labels[2:], locations[2:])
                       if loc in updates or loc in missing)
    return Result(edge.id, Status.WARN, message, check=edge.check.spec, hint=edge.check.spec,
                  evidence={"review": True, "changed": updates, "missing": missing})
