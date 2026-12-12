# Relcheck deployment plan

How to split scaffolding and implementation across parallel agent threads, using the cheapest model that can do each job.

## Model choice

| Model | Use it for |
| --- | --- |
| **Haiku 5.5** | Well-specified, mechanical work with clear tests: plain adapters, file I/O, CLI wiring, CI config, report formatting. |
| **Sonnet 5.5** | Default for real logic: diff mapping, XML normalisation, AST analysis, LLM prompts, repair, code review. |
| **Opus 5.5** | Only two jobs: reviewing the shared contract (WP0) before anyone builds on it, and the final integration (WP10), where bugs cut across all modules. |

Rule of thumb: start a package on the cheaper model; move it up one level only if it fails its tests twice.

## Work packages

| WP | Package | Modules | Model | Depends on |
| --- | --- | --- | --- | --- |
| 0 | Contract and scaffold | `model.py`, base interfaces for adapters / discovery / repair / checks / LLM client, `pyproject.toml`, empty modules, pytest setup, `tests/fixtures/` layout | Sonnet builds, **Opus reviews** | – |
| 1 | Storage and git | `store.py`, `git.py` (blobs, `git diff -U0`, hunk parsing) | Sonnet | 0 |
| 2 | Change mapping | `diff.py` (hunks → same / shifted / edited / deleted, range shifting) | Sonnet | 0 |
| 3 | Simple adapters | `adapters/text.py`, `markup.py`, `pdf.py`, `binary.py` | Haiku | 0 |
| 4 | Office adapter | `adapters/office.py` (unzip, paragraph per line, strip `rsid`, merge runs) | Sonnet | 0 |
| 5 | Static checks | `checks/static.py` (signature and argument checks via AST) | Sonnet | 0 |
| 6 | Runner and reports | `checks/executable.py`, `report/agent.py`, `report/human.py`, exit codes | Haiku | 0 |
| 7 | LLM layer | `llm/client.py`, `checks/llm_judge.py` | Sonnet | 0 |
| 8 | Hook and CI | `hook.py`, GitHub Actions matrix (macOS, Windows, Linux) | Haiku | 0 |
| 9a | Discovery | `discovery/python_ast.py`, `office_xml.py`, `llm.py` | Sonnet | 3, 4, 7 |
| 9b | Repair | `repair/code.py`, `repair/llm.py` | Sonnet | 2, 7 |
| 10 | Integration | `engine.py`, `cli.py` commands, end-to-end smoke test on fixtures | **Opus** | all |

Each PR gets an independent review thread on **Sonnet** (the Reviewer role in AGENTS.md).

## Order

1. **Wave 0:** WP0 alone. Nothing else starts until its contract is reviewed and merged.
2. **Wave 1:** WP1 to WP8 in parallel, eight threads.
3. **Wave 2:** WP9a and WP9b in parallel.
4. **Wave 3:** WP10, then a last review of the whole diff.

The open questions in the plan need a default before Wave 1, so agents don't guess: e.g. Python 3.10+, an OpenAI-compatible LLM client, LLM checks block at confidence ≥ 0.8, and a pending human report blocks commits.

## Branches

- **`dev`**: an integration branch created from `samir`. All work packages merge here by PR; `dev` goes to `main` only when WP10 passes.
- **`wp/<n>-<name>`**: one branch per package, cut from `dev` after the waves it depends on are merged (e.g. `wp/2-diff`).
- **One thread, one branch:** each agent thread works in its own clone, so no worktrees or file locking are needed. Locally, use `git worktree add ../relcheck-wp2 wp/2-diff` if you want to try a branch next to your main checkout.
- **Logs:** each agent writes `_agents/wp<n>.md` as AGENTS.md requires, so logs never conflict.
- **Merging:** squash-merge each PR into `dev` after its review passes and CI is green on all three platforms.

## Before starting

- Push the `samir` branch, so the agent threads can see the plan.
- Give the threads GitHub access to `Fgaoshihao/agent-relcheck`.
- Settle the open-question defaults above.
