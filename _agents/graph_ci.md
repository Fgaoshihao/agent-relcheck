## 2026-12-12 20:10:30 — Diagnose Windows graph newline failure (Implementer)

- **Deliverable:** Fix the failing graph CRLF case.
- **Expected behavior:** LF and CRLF compare equal on all platforms.
- **Scope:** Graph newline test and relevant implementation.
- **Acceptance criteria:** Run graph engine tests and inspect newline bytes.

### Actions

2026-12-12 20:10:30 READ AGENTS.md — Confirm task rules
2026-12-12 20:10:30 READ README.md — Check usage
2026-12-12 20:10:30 READ tests/test_engine.py — Inspect failing case
2026-12-12 20:10:35 READ relcheck/engine.py — Inspect normalization
2026-12-12 20:10:45 RUN python -c (Windows CRLF simulation) — Reproduce false positive
2026-12-12 20:11:05 EDIT tests/test_engine.py — Explicit LF and CRLF bytes
2026-12-12 20:11:05 RUN python -c (LF/CRLF simulation) — Verify both fixture styles
2026-12-12 20:11:06 RUN python -m pytest tests/test_engine.py — Verify graph engine
2026-12-12 20:11:09 RUN git diff --check; git diff — Review fixture patch
2026-12-12 20:11:15 RUN PYTHONPATH="$PWD" python -m pytest tests/test_engine.py — Expose checkout to hooks
