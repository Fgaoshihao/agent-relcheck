# Agent log: wp1 (Implementer, Sonnet)

## 2026-12-12 09:40:00 — WP1 Storage and git

- **Deliverable:** `store.py` (graph/index/config JSON store), `git.py` (blobs, `git diff -U0`, hunk parsing), unit tests.
- **Expected behavior:** graph, index and config round-trip through `.relcheck/`; `git.diff_file` returns a `FileDiff` with hunks as git prints them.
- **Scope:** `store.py`, `git.py`, `tests/test_store.py`, `tests/test_git.py`. `model.py` untouched.
- **Acceptance criteria:** `pytest` passes; round-trip and hunk-semantics tests cover insert, delete, edit, binary, new file.

### Actions

2026-12-12 09:36:00 READ deployment.md — Read WP1 definition
2026-12-12 09:36:30 READ AGENTS.md — Logging rules
2026-12-12 09:37:00 READ src/relcheck/model.py — Contract
2026-12-12 09:37:30 READ plan.en.md — Change detection design
2026-12-12 09:39:00 CREATE src/relcheck/store.py — Graph/index/config store
2026-12-12 09:40:00 CREATE src/relcheck/git.py — Blobs, diff, hunks
2026-12-12 09:42:00 CREATE tests/test_store.py — Store tests
2026-12-12 09:42:30 CREATE tests/test_git.py — Git tests
2026-12-12 09:43:00 RUN pytest -q — 25 passed
