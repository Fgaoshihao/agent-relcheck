## 2026-12-12 09:40:00 — WP7 LLM layer

- **Deliverable:** one-provider LLM client (DeepSeek, Claude, OpenAI; API or CLI) and the LLM-judge check runner.
- **Expected behavior:** `get_client(config.llm)` returns a client whose `judge()` yields a Verdict; the runner maps it to PASS / FAIL / WARN by `llm.confidence_threshold`, ERROR on crash.
- **Scope:** `llm/client.py`, `llm/providers.py`, `checks/llm_judge.py`, `tests/test_llm.py`, README config table. `model.py` untouched.
- **Acceptance criteria:** tests pass with all network and CLI calls mocked.

### Actions

2026-12-12 09:36:00 READ deployment.md — Work package scope
2026-12-12 09:36:10 READ plan.en.md — LLM decisions
2026-12-12 09:36:20 READ src/relcheck/model.py — Contract
2026-12-12 09:36:30 READ src/relcheck/llm/client.py — Interface
2026-12-12 09:36:40 READ src/relcheck/checks/base.py — Runner interface
2026-12-12 09:38:00 EDIT src/relcheck/llm/client.py — Verdict parsing, get_client
2026-12-12 09:38:30 CREATE src/relcheck/llm/providers.py — API and CLI clients
2026-12-12 09:39:00 CREATE src/relcheck/checks/llm_judge.py — Judge runner
2026-12-12 09:39:30 CREATE tests/test_llm.py — Mocked tests
2026-12-12 09:40:00 EDIT README.md — Document extra options
2026-12-12 09:40:10 RUN PYTHONPATH=src python -m pytest -q — 22 passed
