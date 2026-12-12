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
