# Agent log: wp3 (Implementer, Haiku 5.5)

## 2026-12-12 09:40:00 — WP3 Simple adapters

- **Deliverable:** `adapters/text.py`, `markup.py`, `pdf.py`, `binary.py`, unit tests.
- **Expected behavior:** text files are read in place; minified markup gets a one-tag-per-line view in the mirror; PDF text is extracted per page with `## Page N` headings; binary files are one section.
- **Scope:** these four modules and `tests/test_adapters.py` only. No changes to `model.py` or `base.py`.
- **Acceptance criteria:** `pytest` passes; each adapter returns a `File` whose views are repo-relative, UTF-8, LF.

### Actions

2026-12-12 09:30:00 READ plan.en.md — Read design
2026-12-12 09:31:00 READ deployment.md — Read work package
2026-12-12 09:32:00 READ src/relcheck/model.py — Read contract
2026-12-12 09:32:10 READ src/relcheck/adapters/base.py — Read adapter interface
2026-12-12 09:35:00 EDIT src/relcheck/adapters/text.py — Implement text adapter
2026-12-12 09:36:00 EDIT src/relcheck/adapters/binary.py — Implement binary adapter
2026-12-12 09:37:00 EDIT src/relcheck/adapters/markup.py — Implement markup adapter
2026-12-12 09:38:00 EDIT src/relcheck/adapters/pdf.py — Implement PDF adapter
2026-12-12 09:39:00 CREATE tests/test_adapters.py — Unit tests for adapters
2026-12-12 09:40:00 RUN python3 -m pytest -q — Verify adapters (14 passed)

### Notes for review

- `mirror_dir` is read as the absolute `.relcheck/mirror` directory; view paths are computed relative to `repo_root`.
- Markup views are written to `<mirror>/<path>/view<ext>`, PDF to `<mirror>/<path>/text.txt`.
- Text files with CRLF line endings are read in place, so their views are not LF-normalised (the contract's LF rule is not met for these). Flag for review.
- PDF needs the optional `pypdf` dependency; without it `build_views` raises a RuntimeError with the install hint.
