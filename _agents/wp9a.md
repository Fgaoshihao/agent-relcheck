## 2026-12-12 09:45:00 — WP9a Discovery

- **Deliverable:** `discovery/python_ast.py`, `office_xml.py`, `llm.py` (+ shared `Collector` in `discovery/base.py`) and `tests/test_discovery.py`.
- **Expected behavior:** `discover(repo_root, files, graph)` returns only new sections and edges: Python call and path edges (static), Office relationship edges (static), LLM-confirmed implicit edges between prose sections (llm check, accepted at or above `confidence_threshold`).
- **Scope:** `src/relcheck/discovery/`, `tests/test_discovery.py`. `model.py` untouched. All LLM calls mocked.
- **Acceptance criteria:** pytest passes; discovery is idempotent against an existing graph.

### Actions

2026-12-12 09:41:00 READ deployment.md — Work package scope
2026-12-12 09:41:10 READ plan.en.md — Discovery decisions
2026-12-12 09:41:20 READ src/relcheck/model.py — Contract
2026-12-12 09:41:30 READ src/relcheck/adapters/office.py — View layout
2026-12-12 09:41:40 READ src/relcheck/checks/static.py — Check spec conventions
2026-12-12 09:43:00 EDIT src/relcheck/discovery/base.py — Collector helper
2026-12-12 09:43:30 CREATE src/relcheck/discovery/python_ast.py — AST discovery
2026-12-12 09:44:00 CREATE src/relcheck/discovery/office_xml.py — Office rel discovery
2026-12-12 09:44:30 CREATE src/relcheck/discovery/llm.py — LLM discovery
2026-12-12 09:45:00 CREATE tests/test_discovery.py — Mocked tests
2026-12-12 09:45:30 RUN PYTHONPATH=src python -m pytest -q — 109 passed
