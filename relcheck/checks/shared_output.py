"""Advisory Python call-site comparisons for a file already covered by a review."""
from __future__ import annotations

import ast
from collections import Counter, defaultdict
import json


def _scope(body):
    """Include bindings from nested definitions, but never inspect their bodies."""
    pending = list(body)
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            pending.extend(ast.iter_child_nodes(node))


def _bindings(nodes):
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            yield node.id
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield node.name
        elif isinstance(node, ast.alias):
            yield node.asname or node.name.split(".")[0]
        elif isinstance(node, ast.ExceptHandler) and node.name:
            yield node.name


def _stream(expr):
    if (isinstance(expr, ast.Attribute) and expr.attr in ("stdout", "stderr")
            and isinstance(expr.value, ast.Name) and expr.value.id == "sys"):
        return expr.attr
    return None


def _write(call, shadowed):
    fn = call.func
    if isinstance(fn, ast.Name) and fn.id == "print" and "print" not in shadowed:
        if any(kw.arg is None for kw in call.keywords):
            return None
        dest = next((kw.value for kw in call.keywords if kw.arg == "file"), None)
        if dest is None or (isinstance(dest, ast.Constant) and dest.value is None):
            return "stdout"
        return _stream(dest) if "sys" not in shadowed else None
    if isinstance(fn, ast.Attribute) and fn.attr in ("write", "writelines") and "sys" not in shadowed:
        return _stream(fn.value)
    return None


def _index(tree):
    """Direct named calls and top-level stream writes, following one local wrapper."""
    bindings = Counter(_bindings(_scope(tree.body)))
    functions = {node.name: node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and bindings[node.name] == 1}
    shadowed = {"print"} & bindings.keys()
    sys_imported = any(isinstance(n, ast.Import) and any(a.name == "sys" and not a.asname
                                                       for a in n.names) for n in tree.body)
    if not sys_imported or bindings["sys"] != 1:
        shadowed.add("sys")
    callers, callees = defaultdict(dict), defaultdict(set)
    direct, wrappers = defaultdict(list), defaultdict(list)
    for name, fn in functions.items():
        nodes = list(_scope(fn.body))
        if any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in nodes):
            continue
        local = set(_bindings(nodes))
        local.update(n.arg for n in ast.iter_child_nodes(fn.args) if isinstance(n, ast.arg))
        hidden = local | shadowed
        for node in nodes:
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            target = node.func.id
            if target in functions and target not in local and target != name:
                callers[target][name] = min(node.lineno, callers[target].get(name, node.lineno))
                callees[name].add(target)
        # An effect under a feature flag or inside an error path may be caller-specific.
        for statement in fn.body:
            if isinstance(statement, (ast.Return, ast.Raise)):
                break
            if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
                continue
            call = statement.value
            channel = _write(call, hidden)
            if channel:
                direct[name].append((channel, call))
            elif isinstance(call.func, ast.Name) and call.func.id in callees[name]:
                wrappers[name].append(call)
    writes = {name: list(direct[name]) for name in functions}
    # Count a wrapper invocation once per stream even if it contains many writes.
    streams = {name: {channel for channel, _ in rows} for name, rows in direct.items()}
    for name, calls in wrappers.items():
        for call in calls:
            writes[name].extend((channel, call) for channel in sorted(streams[call.func.id]))
    return callers, callees, writes


def _added_write(before, after):
    """Locate an added call even when it precedes an unchanged print."""
    extra = Counter(channel for channel, _ in after) - Counter(channel for channel, _ in before)
    if not extra:
        return None
    old = Counter((channel, ast.dump(call)) for channel, call in before if channel in extra)
    for channel, call in sorted(after, key=lambda item: item[1].lineno):
        if channel in extra:
            key = channel, ast.dump(call)
            if not old[key]:
                return channel, call.lineno
            old[key] -= 1
    return None


def shared_output_notes(path, before, after, reviewed, limit):
    """Suggest comparing existing and new call sites. No graph mutations or verdicts."""
    if limit <= 0 or not reviewed:
        return []
    old_calls, old_targets, old_writes = _index(before)
    calls, targets, writes = _index(after)
    notes = []
    for name, sites in calls.items():
        retained = sites.keys() & old_calls[name].keys()
        added = sites.keys() - old_calls[name].keys()
        if not retained or not added:
            continue
        if (name not in reviewed and reviewed.isdisjoint(retained)
                and not reviewed.intersection(old_targets[name], targets[name])):
            continue
        effect = _added_write(old_writes[name], writes[name])
        if not effect:
            continue
        channel, line = effect
        old, new = min(retained, key=sites.get), min(added, key=sites.get)
        label = json.dumps(path, ensure_ascii=False)[1:-1]
        if len(label) > 96 or max(map(len, (name, old, new))) > 64:
            continue
        notes.append(f"Shared output: {label}::{name}:{line} adds {channel}. "
                     f"Recheck exact output via {old}:{sites[old]}. "
                     f"Is the extra output only for {new}:{sites[new]}?")
        if len(notes) >= limit:
            return notes
    return notes
