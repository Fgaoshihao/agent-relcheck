"""Static checks: a path-exists check. (Signature checks were removed; see plan.en.md.)

Specs understood:
  "exists"         the `to` section's file exists in the repo.
  "exists:<path>"  the given repo-relative path exists.
"""
from __future__ import annotations

from relcheck.checks.base import CheckContext, CheckRunner
from relcheck.model import Edge, Result, Status


class StaticRunner(CheckRunner):
    def run(self, edge: Edge, ctx: CheckContext) -> Result:
        spec = edge.check.spec.strip()
        try:
            if spec == "exists" or spec.startswith("exists:"):
                return self._exists(edge, ctx, spec)
            if spec == "signature":
                return Result(edge.id, Status.ERROR, "The static signature check was removed.", check=spec,
                              hint="In .relcheck/graph.json, set check.type to executable and "
                                   "check.spec to a script that verifies the expected behavior.")
            return Result(edge.id, Status.ERROR, f"unknown static check '{spec}'", check=spec)
        except Exception as exc:  # contract: never raise
            return Result(edge.id, Status.ERROR, f"static check crashed: {exc}", check=spec)

    def _exists(self, edge: Edge, ctx: CheckContext, spec: str) -> Result:
        path = spec.split(":", 1)[1] if ":" in spec else ctx.to_section.file
        if (ctx.repo_root / path).exists():
            return Result(edge.id, Status.PASS, f"{path} exists", check=spec)
        return Result(edge.id, Status.FAIL, f"{path} does not exist", expected=path,
                      actual="missing", check=spec,
                      hint=f"Create {path} or update the reference to it.")
