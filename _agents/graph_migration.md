
## 2026-12-13 14:40:43 — Preserve existing graph data

- **Deliverable:** Read legacy AST edges and explain signature check migration.
- **Expected behavior:** Round-trip the source field and report an actionable error.
- **Scope:** Graph model, static checks and focused tests.
- **Acceptance criteria:** No automatic AST discovery, legacy data preserved, static check and model tests pass.

### Actions

2026-12-13 14:40:43 READ AGENTS.md — Check repository instructions
2026-12-13 14:40:43 READ README.md — Confirm integration workflow
2026-12-13 14:40:52 RUN git show 232c3ce:src/relcheck/discovery/python_ast.py — Identify legacy AST values
2026-12-13 14:40:52 RUN cat tests/test_static.py tests/test_model.py relcheck/checks/static.py; rg Source relcheck/model.py — Review graph and tests
2026-12-13 14:41:07 RUN git show 232c3ce:src/relcheck/checks/static.py; rg relcheck/report/human.py — Confirm migration hint visibility
2026-12-13 14:41:07 EDIT tests/test_model.py — Check old AST round-trip
2026-12-13 14:41:07 EDIT tests/test_static.py — Check signature migration guidance
2026-12-13 14:41:07 RUN python -m pytest tests/test_model.py tests/test_static.py — Reproduce legacy graph failures
2026-12-13 14:41:18 EDIT relcheck/model.py — Preserve legacy AST provenance
2026-12-13 14:41:18 EDIT relcheck/checks/static.py — Explain signature migration
2026-12-13 14:41:18 RUN python -m pytest tests/test_model.py tests/test_static.py — Verify graph migration
2026-12-13 14:41:18 RUN git diff --check; git diff — Inspect focused changes
