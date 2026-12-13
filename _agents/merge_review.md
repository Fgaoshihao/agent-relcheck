## 2026-12-13 14:39:19 — Review graph hook integration

- **Deliverable:** Report graph staged-hook behavior and concrete integration risks.
- **Expected behavior:** Validate the index and preserve unstaged edits on supported systems.
- **Scope:** Read-only origin/dev review, first commit, isolation and Windows.
- **Acceptance criteria:** Supply evidence and minimal fixes for confirmed issues.

### Actions

2026-12-13 14:39:19 READ AGENTS.md — Confirm review scope
2026-12-13 14:39:19 READ README.md — Check local usage
2026-12-13 14:39:19 RUN git show origin/dev:README.md; git show c242e61 --stat — Identify staged changes
2026-12-13 14:39:25 RUN git show dev:{engine,git,hook}.py; git show c242e61 tests — Check staged isolation and coverage
2026-12-13 14:39:44 RUN git show dev:{engine,checks/executable,store}.py and plan.zh.md — Trace runner and config contract
2026-12-13 14:39:44 RUN git show origin/dev:tests/test_engine.py; git log origin/dev _agents — Review relevant tests and logs
2026-12-13 14:39:52 RUN git show origin/dev:_run_check.py; git show HEAD:relcheck/_run_check.py; git diff _agents — Check collisions and compatibility
2026-12-13 14:40:01 RUN git diff model.py; git show static.py llm_judge.py; git show original discovery — Establish legacy graph migration risks
2026-12-13 14:40:24 RUN git diff tests/test_model.py; git show engine.py,cli.py — Confirm legacy fixture and Windows
2026-12-13 14:40:45 RUN python -B with git show origin/dev:src/relcheck/model.py — Confirm legacy AST load failure

### Findings at dev f10707e

- In `src/relcheck/engine.py` lines 249–264 the scratch graph is taken from the working tree. An unstaged unlink can suppress a required check. Rebuild the scratch store from staged files, clear leftover scripts, and protect uncommitted state on adoption.
- With no HEAD, the baseline branch at lines 320–322 skips all new views. Initially synced edges never fire. Mark applicable edges stale on the first staged check.
- In `src/relcheck/model.py` line 251 legacy AST provenance prevents old graphs from loading. Keep the old source value readable and explicitly report retired signature checks.
- In `tests/test_engine.py` line 357 the subprocess still assumes a src layout. Use the actual package root. Review subprocess encoding for Windows where the default code page can differ from UTF-8.

Review used code tracing and an in-memory deserialization check. No native Windows run was performed by this reviewer.
