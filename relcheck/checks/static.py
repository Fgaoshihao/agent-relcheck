"""Static checks (WP5): signature/argument checks via `ast`, and path-exists checks.

Edge convention: `from` is the caller/user, `to` is the callee/target.

Specs understood:
  "signature"      every call in the `from` section to the function defined in the `to`
                   section binds to its current signature.
  "exists"         the `to` section's file exists in the repo.
  "exists:<path>"  the given repo-relative path exists.
"""
from __future__ import annotations

import ast
import textwrap
from typing import Optional, Union

from relcheck.checks.base import CheckContext, CheckRunner
from relcheck.model import Edge, Result, Status

FuncDef = Union[ast.FunctionDef, ast.AsyncFunctionDef]


def _parse(text: str) -> ast.Module:
    return ast.parse(textwrap.dedent(text))


def find_function(tree: ast.AST, name: Optional[str]) -> Optional[FuncDef]:
    """The function called `name`, or the first function if `name` is None."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if name is None or node.name == name:
                return node
    return None


def format_signature(fn: FuncDef) -> str:
    return f"{fn.name}({ast.unparse(fn.args)})"


def find_calls(tree: ast.AST, name: str) -> list[ast.Call]:
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if (isinstance(f, ast.Name) and f.id == name) or (
                    isinstance(f, ast.Attribute) and f.attr == name):
                calls.append(node)
    return calls


def bind_error(fn: FuncDef, call: ast.Call, skip_first: bool = False) -> Optional[str]:
    """Why `call` cannot bind to `fn`'s parameters, or None if it can.

    Calls using *args/**kwargs cannot be checked and are accepted. `skip_first` drops
    self/cls (method called through an attribute).
    """
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return None
    a = fn.args
    positional = [p.arg for p in (*a.posonlyargs, *a.args)]
    skipped = 0
    if skip_first and positional and positional[0] in ("self", "cls"):
        positional = positional[1:]
        skipped = 1
    n_pos_only = max(0, len(a.posonlyargs) - skipped)
    kwonly = [p.arg for p in a.kwonlyargs]
    kw_required = {p.arg for p, d in zip(a.kwonlyargs, a.kw_defaults) if d is None}
    n_defaults = len(a.defaults)
    required = set(positional[: len(positional) - n_defaults]) if n_defaults else set(positional)

    if len(call.args) > len(positional) and a.vararg is None:
        return f"too many positional arguments: got {len(call.args)}, accepts {len(positional)}"
    bound = set(positional[: len(call.args)])
    for kw in call.keywords:
        k = kw.arg
        if k in bound:
            return f"argument '{k}' given twice"
        if k in positional[n_pos_only:] or k in kwonly:
            bound.add(k)
        elif a.kwarg is None:
            return f"unexpected keyword argument '{k}'"
    missing = sorted((required | kw_required) - bound)
    if missing:
        return "missing required argument(s): " + ", ".join(missing)
    return None


class StaticRunner(CheckRunner):
    def run(self, edge: Edge, ctx: CheckContext) -> Result:
        spec = edge.check.spec.strip()
        try:
            if spec == "signature":
                return self._signature(edge, ctx)
            if spec == "exists" or spec.startswith("exists:"):
                return self._exists(edge, ctx, spec)
            return Result(edge.id, Status.ERROR, f"unknown static check '{spec}'", check=spec)
        except Exception as exc:  # contract: never raise
            return Result(edge.id, Status.ERROR, f"static check crashed: {exc}", check=spec)

    def _signature(self, edge: Edge, ctx: CheckContext) -> Result:
        spec = edge.check.spec
        callee_text = ctx.new_text.get(ctx.to_section.id)
        caller_text = ctx.new_text.get(ctx.from_section.id)
        if callee_text is None or caller_text is None:
            return Result(edge.id, Status.ERROR, "section text missing", check=spec)
        try:
            callee_tree, caller_tree = _parse(callee_text), _parse(caller_text)
        except SyntaxError as exc:
            return Result(edge.id, Status.ERROR, f"cannot parse Python: {exc}", check=spec)
        symbol = ctx.to_section.symbol
        name = symbol.split("::")[-1] if symbol else None
        fn = find_function(callee_tree, name)
        if fn is None:
            return Result(edge.id, Status.FAIL, f"function '{name}' not found in "
                          f"{ctx.to_section.file}", expected=name, actual="missing", check=spec,
                          hint="The function was renamed, moved or deleted; update its callers.")
        new_sig = format_signature(fn)
        calls = find_calls(caller_tree, fn.name)
        old_sig = None
        old_text = ctx.old_text.get(ctx.to_section.id)
        if old_text:
            try:
                old_fn = find_function(_parse(old_text), fn.name)
                old_sig = format_signature(old_fn) if old_fn else None
            except SyntaxError:
                pass
        for call in calls:
            err = bind_error(fn, call, skip_first=isinstance(call.func, ast.Attribute))
            if err:
                line = ctx.from_section.lines[0] + call.lineno - 1
                hint = f"Update the call at {ctx.from_section.file}:{line} to match {new_sig}."
                if old_sig and old_sig != new_sig:
                    hint = f"Signature changed from {old_sig}. " + hint
                return Result(edge.id, Status.FAIL, f"call does not match signature: {err}",
                              expected=new_sig, actual=ast.unparse(call), check=spec, hint=hint,
                              evidence={"file": ctx.from_section.file, "line": line})
        return Result(edge.id, Status.PASS, f"{len(calls)} call(s) match {new_sig}",
                      expected=new_sig, check=spec)

    def _exists(self, edge: Edge, ctx: CheckContext, spec: str) -> Result:
        path = spec.split(":", 1)[1] if ":" in spec else ctx.to_section.file
        if (ctx.repo_root / path).exists():
            return Result(edge.id, Status.PASS, f"{path} exists", check=spec)
        return Result(edge.id, Status.FAIL, f"{path} does not exist", expected=path,
                      actual="missing", check=spec,
                      hint=f"Create {path} or update the reference to it.")
