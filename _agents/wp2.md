# Agent log: wp2 (Implementer, Sonnet)

## 2026-12-12 09:40:00 — WP2 Change mapping

- **Deliverable:** `src/relcheck/diff.py` mapping `FileDiff` hunks to `SectionChange` (same / shifted / edited / deleted, shifted ranges) and `apply_changes`; `tests/test_diff.py`.
- **Expected behavior:** an untouched section shifts by the net delta of hunks above it (plan example: +3 lines moves 40-45 to 43-48); touched sections are edited; fully removed ones are deleted; changed binaries are edited.
- **Scope:** `diff.py` and its tests only. `model.py` unchanged.
- **Acceptance criteria:** `pytest` passes; behaviour matches the Change detection table in plan.en.md.

### Actions

2026-12-12 09:40:10 READ deployment.md — Read WP2 definition
2026-12-12 09:40:20 READ plan.en.md — Read change detection rules
2026-12-12 09:40:30 READ src/relcheck/model.py — Read contract
2026-12-12 09:42:00 CREATE src/relcheck/diff.py — Implement mapping
2026-12-12 09:43:00 CREATE tests/test_diff.py — Unit tests
2026-12-12 09:44:00 RUN pytest -q — Verify (two test expectations fixed)
