# Agent log: wp0-review (Reviewer, Opus)

## 2026-12-12 09:30:53 — Review WP0 contract and merge into dev

- **Deliverable:** Reviewed and fixed `model.py` and base interfaces on `wp/0-contract`, squash-merged into `dev`.
- **Expected behavior:** Wave 1 packages can build on the contract without guessing shared types; `pytest` passes.
- **Scope:** `src/relcheck/model.py`, `*/base.py`, `llm/client.py`, `tests/test_model.py`.
- **Acceptance criteria:** contract matches plan.en.md Decisions; pytest green.

### Findings (all fixed)

- `File.baseline` was one hash, but Office files have several views: now `baselines` (view -> blob).
- No type for `.relcheck/index.json`: added `Index` with `index_to_dict` / `index_from_dict`.
- WP1 (git.py) and WP2 (diff.py) run in parallel with no shared output type: added `FileDiff` (incl. binary flag) and `SectionChange`; documented git's zero-count hunk semantics on `Hunk`.
- FAIL/WARN/ERROR to exit code mapping was implicit: documented on `Status`, added `exit_code()`; documented who downgrades non-blocking and low-confidence failures.
- No way for checks/discovery/repair to get the one configured LLM: added `llm.client.get_client(config)` stub for WP7.
- `LLMConfig` dropped unknown keys (API key env, CLI command): kept in `options`, added `config_to_dict`.
- `to_dict` renamed `from_` only at top level: now at any depth.
- Added `Graph.section`, `edges_of`, `new_id` so parallel packages generate ids the same way.

### Actions

2026-12-12 09:30:53 READ plan.en.md — Check Decisions
2026-12-12 09:30:53 READ deployment.md — Check WP scope
2026-12-12 09:30:53 READ src/relcheck/model.py — Review contract
2026-12-12 09:30:53 READ src/relcheck/adapters/base.py — Review interface
2026-12-12 09:30:53 READ src/relcheck/checks/base.py — Review interface
2026-12-12 09:30:53 READ src/relcheck/discovery/base.py — Review interface
2026-12-12 09:30:53 READ src/relcheck/repair/base.py — Review interface
2026-12-12 09:30:53 READ src/relcheck/llm/client.py — Review interface
2026-12-12 09:30:53 EDIT src/relcheck/model.py — Fix contract gaps
2026-12-12 09:30:53 EDIT src/relcheck/checks/base.py — Document status rules
2026-12-12 09:30:53 EDIT src/relcheck/llm/client.py — Add get_client stub
2026-12-12 09:30:53 EDIT tests/test_model.py — Cover new contract
2026-12-12 09:30:53 RUN python -m pytest -q — Verify contract
