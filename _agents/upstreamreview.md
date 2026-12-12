## 2026-12-12 19:43:46 — Review upstream graph design

- **Deliverable:** Code-grounded integration observations for the implementer.
- **Expected behavior:** Separate confirmed implementation from design aspirations.
- **Scope:** Static review of origin/dev, no code changes or tests.
- **Acceptance criteria:** Two to four actionable findings including integration risks.

### Actions

2026-12-12 19:43:46 RUN git show origin/dev:AGENTS.md; git show origin/dev:README.md — Read upstream project instructions
2026-12-12 19:43:46 READ AGENTS.md — Check review protocol
2026-12-12 19:43:46 READ README.md — Check documented behavior
2026-12-12 19:43:55 RUN git diff --stat origin/main...origin/dev — Confirm remote change scope
2026-12-12 19:43:55 RUN git show origin/dev:_agents/wp10.md — Verify integration assumptions
2026-12-12 19:43:55 READ _agents/wp10.md — Compare documented limitations
2026-12-12 19:43:55 RUN git show origin/dev:src/relcheck/engine.py; git show origin/dev:src/relcheck/hook.py — Review discovery and hooks
2026-12-12 19:43:55 READ src/relcheck/engine.py — Inspect graph lifecycle
2026-12-12 19:43:55 READ src/relcheck/hook.py — Confirm hook command
2026-12-12 19:44:03 RUN git show origin/dev:src/relcheck/engine.py; git show and grep discovery, repair, checks and model — Trace checks and defaults
2026-12-12 19:44:03 READ src/relcheck/discovery/llm.py — Inspect model discovery limits
2026-12-12 19:44:03 READ src/relcheck/checks/static.py — Check syntax-only scope
2026-12-12 19:44:03 READ src/relcheck/checks/llm_judge.py — Verify verdict handling
2026-12-12 19:44:03 READ src/relcheck/model.py — Confirm initial edge state
2026-12-12 19:44:10 RUN git show origin/dev:src/relcheck/discovery/base.py; git show origin/dev:src/relcheck/discovery/python_ast.py; git show origin/dev:src/relcheck/repair/code.py; git show origin/dev:tests/test_engine.py; git show origin/dev:src/relcheck/diff.py — Trace repair and dependencies
2026-12-12 19:44:10 READ src/relcheck/discovery/base.py — Confirm discovered edge defaults
2026-12-12 19:44:10 READ src/relcheck/discovery/python_ast.py — Inspect static edge kinds
2026-12-12 19:44:10 READ src/relcheck/repair/code.py — Check relocation scope
2026-12-12 19:44:10 READ tests/test_engine.py — Review coverage references
2026-12-12 19:44:10 READ src/relcheck/diff.py — Verify hunk semantics

### Findings for upstream dev at 232c3ce

- A working-tree check runs from the Git hook. An unstaged repair can conceal a staged defect. Preserve a separate staged validation path.
- Newly linked edges start SYNCED and only run if an endpoint changes. Mark new manual links STALE for an initial verdict. An executable script edit alone also needs an explicit dependency.
- Hunk mapping tracks pure shifts without rerunning checks. Deleted endpoints are looked up by symbol or unique text only in the original file by default. Unresolved events persist until a manual relink or unlink.
- Discovery finds static call and resource relations. Behavioral changes with unchanged signatures still need executable assertions. The no-LLM initialization option only applies to discovery. Configured models can still be used for subsequent repair and judging.

Static evidence only. No project code or tests executed.
