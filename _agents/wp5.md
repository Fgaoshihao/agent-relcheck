## 2026-12-12 09:40:00 — WP5 static checks

- **Deliverable:** `checks/static.py` (StaticRunner: signature/argument checks via AST, path-exists) and `tests/test_static.py`.
- **Expected behavior:** a call that no longer binds to the callee's signature yields FAIL with expected/actual/hint; matching calls PASS; crashes yield ERROR.
- **Scope:** only `checks/static.py`, its tests, this log.
- **Acceptance criteria:** pytest passes; model.py untouched.

### Actions

2026-12-12 09:35:00 READ deployment.md — Find WP5 definition
2026-12-12 09:36:00 READ src/relcheck/model.py — Read contract
2026-12-12 09:37:00 READ src/relcheck/checks/base.py — Read runner interface
2026-12-12 09:38:00 CREATE src/relcheck/checks/static.py — Implement StaticRunner
2026-12-12 09:39:00 CREATE tests/test_static.py — Unit tests
2026-12-12 09:40:00 RUN PYTHONPATH=src python -m pytest -q — Verify (12 passed)

## 2026-12-13 03:00:00 — Remove signature checks and Python AST discovery

- **Deliverable:** signature check and `discovery/python_ast.py` removed; `link` defaults to LLM (or executable with `--spec`); docs updated.
- **Expected behavior:** `relcheck init` finds no Python call edges; no `signature` spec.
- **Scope:** `checks/static.py`, `discovery/python_ast.py`, engine, cli, tests, plan files, README, deployment.md.
- **Acceptance criteria:** full pytest passes. Human direction: Samir chose to drop both features, following the teammate's version.

### Actions

2026-12-13 03:00:00 EDIT src/relcheck/checks/static.py — Keep exists check only
2026-12-13 03:00:10 EDIT src/relcheck/engine.py — Drop AST discoverer, new link default
2026-12-13 03:00:20 EDIT src/relcheck/model.py — Remove Source.AST
2026-12-13 03:00:30 EDIT tests/ — Remove signature and AST tests
2026-12-13 03:01:00 EDIT plan.en.md — Removed features
2026-12-13 03:01:10 EDIT plan.zh.md — Removed features
2026-12-13 03:01:20 EDIT README.md — Module layout
2026-12-13 03:01:30 RUN pytest -q — Verify
