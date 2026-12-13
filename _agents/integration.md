## 2026-12-12 19:42:39 — Merge local work with upstream

- **Deliverable:** Local integration branch and a summary of new upstream ideas.
- **Expected behavior:** Keep the local TOML workflow and make the remote functionality available.
- **Scope:** Remote branches main, dev and relcheck-mvp plus the local 0.4.0 source.
- **Acceptance criteria:** Preserve the originals, resolve conflicts, document entry points, report verification limits, no push or benchmark.

### Actions

2026-12-12 19:42:39 RUN git ls-remote; git clone --no-checkout; git log --all; git branch -r; git ls-tree; git merge-base; git rev-list — Map remote history
2026-12-12 19:42:39 READ AGENTS.md — Check project instructions
2026-12-12 19:42:39 READ README.md — Compare three branch workflows
2026-12-12 19:42:39 READ pyproject.toml — Check package requirements
2026-12-12 19:42:39 RUN git switch -c integration/relcheck-local --no-track origin/dev — Isolate merge
2026-12-12 19:42:39 RUN python3 -V — Inspect default interpreter
2026-12-12 19:45:05 READ src/relcheck/__init__.py — Review graph integration constraints
2026-12-12 19:45:05 READ src/relcheck/__main__.py — Review graph integration constraints
2026-12-12 19:45:05 READ src/relcheck/cli.py — Review graph integration constraints
2026-12-12 19:45:05 READ src/relcheck/engine.py — Review graph integration constraints
2026-12-12 19:45:05 READ src/relcheck/model.py — Review graph integration constraints
2026-12-12 19:45:05 READ src/relcheck/hook.py — Review graph integration constraints
2026-12-12 19:45:05 READ src/relcheck/report/__init__.py — Review graph integration constraints
2026-12-12 19:45:05 READ src/relcheck/repair/__init__.py — Review graph integration constraints
2026-12-12 19:45:05 READ src/relcheck/llm/providers.py — Review graph integration constraints
2026-12-12 19:45:05 READ .gitignore — Review graph integration constraints
2026-12-12 19:45:05 READ .github/workflows/ci.yml — Review graph integration constraints
2026-12-12 19:45:05 READ tests/conftest.py — Review graph integration constraints
2026-12-12 19:45:05 READ tests/test_hook.py — Review graph integration constraints
2026-12-12 19:45:05 READ tests/test_engine.py — Review graph integration constraints
2026-12-12 19:45:05 READ _agents/wp10.md — Review graph integration constraints
2026-12-12 19:45:05 READ _agents/upstreamreview.md — Review graph integration constraints
2026-12-12 19:45:05 RUN git show origin/relcheck-mvp:{demo/check_page.py,relcheck.json,relcheck.py,tests/test_relcheck.py,.gitignore,.gitattributes} — Inspect PDF example layout
2026-12-12 19:45:05 RUN rg relcheck tests; python3 -V; python3.12 -I -c 'import importlib.util' — Inspect imports and runtimes
2026-12-12 19:45:05 RUN git merge --no-ff --no-commit origin/relcheck-mvp — Merge PDF branch
2026-12-12 19:45:23 RUN git mv demo relcheck.json relcheck.py requirements-demo.txt tests/test_relcheck.py examples/pdf/ — Isolate PDF implementation
2026-12-12 19:45:23 EDIT README.md — Link separate PDF example
2026-12-12 19:45:23 EDIT .gitignore — Separate PDF ignore rules
2026-12-12 19:45:23 RUN git commit — Record PDF branch integration
2026-12-12 19:45:23 RUN python3 zipfile comparison — Confirm current source matches
2026-12-12 19:45:23 RUN git read-tree --empty; git add -f -- .; git write-tree; git commit-tree; git update-ref — Snapshot original local tree
2026-12-12 19:45:23 RUN git merge --allow-unrelated-histories --no-ff --no-commit snapshot/local-0.4.0 — Combine independent project histories
2026-12-12 19:47:00 RUN git mv src/relcheck/* relcheck/; git mv relcheck/report.py relcheck/report/manifest.py — Consolidate Python import paths
2026-12-12 19:47:00 RUN git rm src/relcheck/__init__.py; git rm -f setup.cfg — Consolidate duplicate package declarations
2026-12-12 19:47:00 EDIT relcheck/cli.py — Combine package entry points
2026-12-12 19:47:00 EDIT relcheck/manifest_cli.py — Combine package entry points
2026-12-12 19:47:00 EDIT relcheck/__init__.py — Combine package entry points
2026-12-12 19:47:00 EDIT relcheck/__main__.py — Combine package entry points
2026-12-12 19:47:00 EDIT relcheck/report/__init__.py — Combine package entry points
2026-12-12 19:47:00 EDIT .github/workflows/verify.yml — Combine package entry points
2026-12-12 19:47:00 EDIT .gitignore — Combine package entry points
2026-12-12 19:47:00 EDIT pyproject.toml — Combine package entry points
2026-12-12 19:49:02 READ tests/test_model.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ tests/test_brief.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ tests/test_staged.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ examples/pdf/relcheck.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ examples/pdf/requirements-demo.txt — Inspect compatibility and behavior
2026-12-12 19:49:02 READ relcheck/repair/code.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ relcheck/discovery/llm.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ relcheck/discovery/python_ast.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ relcheck/checks/static.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ relcheck/checks/executable.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ relcheck/llm/client.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ relcheck/adapters/pdf.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ relcheck/adapters/office.py — Inspect compatibility and behavior
2026-12-12 19:49:02 READ plan.zh.md — Inspect compatibility and behavior
2026-12-12 19:49:02 READ deployment.md — Inspect compatibility and behavior
2026-12-12 19:49:02 RUN git diff origin/wp/10-integration origin/dev; git log origin/main..origin/dev — Check upstream completeness
2026-12-12 19:49:02 RUN python3 -B -m relcheck --help; python3.12 -B -m relcheck --help — Inspect both command families
2026-12-12 19:49:02 EDIT README.md — Explain the combined interface
2026-12-12 19:49:02 CREATE docs/graph.md — Preserve graph setup guide
2026-12-12 19:49:02 CREATE docs/merge.md — Explain differences and limits
2026-12-12 19:49:02 EDIT examples/pdf/README.md — Isolate PDF Git root
2026-12-12 19:49:02 EDIT docs/report-demo.md — Trim extra final line
2026-12-12 19:49:24 READ relcheck/discovery/office_xml.py — Verify XML relationship discovery
2026-12-12 19:49:24 RUN git diff --cached --check; git ls-files -u — Check conflicts and whitespace
2026-12-12 19:49:24 RUN python3.12 -B (ast, tomllib, git ls-tree) — Validate imports and archive
2026-12-12 19:49:26 RUN python3.12 -m pip wheel --no-build-isolation --no-deps --no-index — Validate merged wheel
2026-12-12 19:50:08 RUN git fetch origin main dev relcheck-mvp — Confirm current upstream revisions
2026-12-12 19:50:08 RUN python3.12 -B -m relcheck <command> --help — Inspect packaged command routing
2026-12-12 19:50:08 RUN git diff --cached --check; git commit; git merge-base --is-ancestor; git status — Verify and finish merge

### Outcome

Combined the local project snapshot, upstream dev (including main and samir), and the separate PDF MVP on a local branch. Both CLI families appear in help. Python syntax, TOML, internal documentation links, source inventory and offline wheel packaging were checked. The PDF program retains its independent Git-root requirement. The TOML and graph stores have different semantics and remain separate. No hook installation, model call for relationship checking, functional test suite, benchmark run or push.

## 2026-12-12 20:08:01 — Diagnose failed integration CI

- **Deliverable:** Identify failed jobs and resolve the confirmed causes.
- **Expected behavior:** Verification and supported CI platforms use the intended package.
- **Scope:** Integration branch only. No benchmark or external model calls.
- **Acceptance criteria:** Reproduce or explain each reported failure and verify affected paths.

### Actions

2026-12-12 20:08:01 READ AGENTS.md — Check task guidance
2026-12-12 20:08:01 RUN git status; git log; git ls-remote — Check branch and revision
2026-12-12 20:08:01 READ .github/workflows/ci.yml — Inspect platform matrix
2026-12-12 20:08:01 READ .github/workflows/verify.yml — Inspect verification job
2026-12-12 20:08:01 RUN python3 -V; python3 -m pip --version — Identify default Python
2026-12-12 20:08:01 RUN GitHub Actions lookup — Identify failed jobs
2026-12-12 20:08:01 READ README.md — Check documented behavior
2026-12-12 20:09:34 RUN git remote -v; git log; git status — Confirm remote target
2026-12-12 20:09:34 RUN python -m pip list; ls — Inspect test dependencies
2026-12-12 20:09:34 RUN python -m venv; pip install pytest — Prepare isolated local tests
2026-12-12 20:10:22 RUN GitHub Actions push runs, jobs, logs — Diagnose Windows failures
2026-12-12 20:10:22 RUN ls relcheck; cat tests/test_staged.py tests/test_planner.py — Trace Git snapshot assumptions
2026-12-12 20:10:26 RUN cat relcheck/staged.py relcheck/nodes.py — Inspect fingerprint and snapshot handling
2026-12-12 20:10:31 RUN cat relcheck/{imports,calibration}.py tests/test_calibration.py — Inspect paths and hashes
2026-12-12 20:10:37 RUN cat relcheck/{config,manifest_cli,cli}.py; tail relcheck/report/manifest.py — Inspect CLI encoding and paths
2026-12-12 20:10:37 RUN cat .githooks/pre-commit tests/test_examples.py — Check hook and subprocess decoding
2026-12-12 20:10:44 RUN cat evaluation/compare_selection.py; rg encoding and newline handling — Identify affected call sites
2026-12-12 20:10:58 RUN rg staged, hashes, and index tests; cat relcheck/probe.py — Check performance and existing guarantees
2026-12-12 20:11:06 READ .gitattributes — Confirm checkout policy
2026-12-12 20:11:06 RUN pytest tests/test_staged.py with core.autocrlf=true and cp1252 — Reproduce Windows report and fingerprints
2026-12-12 20:11:34 RUN git diff; head tests/test_verification.py; rg CLI tests — Plan regression coverage
2026-12-12 20:11:56 RUN python -m pip install -e ".[dev]" --no-build-isolation — Match CI editable installation
2026-12-12 20:12:35 RUN git ls-files --stage; git show — Check nested index paths
2026-12-12 20:12:35 EDIT relcheck/cli.py — Emit UTF-8 CLI reports
2026-12-12 20:12:35 EDIT relcheck/staged.py — Compare Git blobs before checkout
2026-12-12 20:12:35 EDIT relcheck/calibration.py — Compare native check paths
2026-12-12 20:12:35 EDIT relcheck/config.py — Reject drive-qualified paths
2026-12-12 20:12:35 RUN pytest tests/test_staged.py tests/test_examples.py with autocrlf cp1252 — Validate simulated Windows fixes
2026-12-12 20:13:15 EDIT tests/test_planner.py — Preserve index byte comparison
2026-12-12 20:13:15 EDIT tests/test_calibration.py — Cover Windows drive paths
2026-12-12 20:13:15 EDIT tests/test_staged.py — Cover CRLF and legacy encoding
2026-12-12 20:13:15 EDIT tests/test_examples.py — Decode CLI output as UTF-8
2026-12-12 20:13:15 RUN python -m pytest -q — Run entire local suite
2026-12-12 20:13:27 RUN git diff --check; git diff; git status — Review scoped changes
2026-12-12 20:13:27 READ _agents/graph_ci.md — Confirm graph regression checks
2026-12-12 20:13:41 RUN rg README.md; git log; git ls-remote — Check docs and branch tip
2026-12-12 20:14:08 EDIT README.md — Explain encoding and staged fingerprints
2026-12-12 20:14:08 EDIT relcheck/staged.py — Reuse unchanged dependency reads
2026-12-12 20:14:08 EDIT relcheck/config.py — Validate normalized path drives
2026-12-12 20:14:08 EDIT tests/test_calibration.py — Cover normalized drive paths
2026-12-12 20:14:08 RUN python -m pytest -q; git diff --check — Recheck final code and whitespace
2026-12-12 20:14:14 RUN relcheck verify; relcheck calibrate — Match independent verification workflow
2026-12-12 20:14:41 RUN git diff; git ls-remote — Review final branch state
2026-12-12 20:14:41 RUN git add; git diff --cached --check — Stage verified integration fixes
2026-12-12 20:14:41 RUN git commit; git push origin HEAD:refs/heads/integration/relcheck-local — Update existing integration branch
2026-12-12 20:14:41 RUN GitHub Actions status and logs — Verify remote test results

Local checks: 178 passed, 36 subtests passed. All three manifest relationships and the page-number calibration passed. The Windows matrix will run on push.

## 2026-12-13 14:38:47 — Integrate new team commits

- **Deliverable:** Merge teammates' updates into the existing integration branch.
- **Expected behavior:** Keep the manifest and graph workflows usable together.
- **Scope:** Integration branch only, preserving the existing self-check scope.
- **Acceptance criteria:** Confirm new upstream history, verify behavior and check CI.

### Actions

2026-12-13 14:38:47 READ AGENTS.md — Check repository guidance
2026-12-13 14:38:47 RUN git status; git branch; git log; git remote — Identify starting point
2026-12-13 14:38:47 READ README.md — Review integration setup
2026-12-13 14:38:47 RUN git fetch origin; git log; git branch — Identify newly pushed commits
2026-12-13 14:38:56 READ docs/merge.md — Locate upstream counterparts
2026-12-13 14:38:56 RUN git merge-base; git log; git diff; git ls-tree — Inspect dev changes and ancestry
2026-12-13 14:39:20 RUN GitHub Actions push jobs — Check dev CI baseline
2026-12-13 14:39:20 RUN git diff; git show; cat; git merge-tree — Preview conflicting files and runners
2026-12-13 14:39:32 RUN GitHub Actions failed dev logs — Determine integration test risks
2026-12-13 14:39:32 RUN git diff 232c3ce..origin/dev; cat docs/graph.md — Read team decisions and graph changes
2026-12-13 14:39:43 RUN git show origin/dev:plan.zh.md; cat relcheck/git.py — Check integration policy and scratch
2026-12-13 14:39:52 RUN git show tests/test_engine.py; git diff — Verify Windows fix retained
2026-12-13 14:39:52 RUN git merge --no-commit --no-ff origin/dev — Integrate seven team commits
2026-12-13 14:40:08 RUN git status; git ls-files -u; rg; cat relcheck/cli.py — Check merged command dispatcher
2026-12-13 14:40:08 RUN git checkout --ours README.md; git checkout --theirs relcheck/_run_check.py; git rm relcheck/discovery/python_ast.py — Resolve upstream layout conflicts
2026-12-13 14:40:08 RUN rg graph and hook references; cat relcheck/store.py — Check paths and graph persistence
2026-12-13 14:40:18 RUN sed relcheck/engine.py; cat relcheck/model.py; head tests/test_engine.py — Verify staged semantics and migration
2026-12-13 14:40:43 RUN cat relcheck/checks/executable.py tests/test_executable.py; sed relcheck/git.py tests/test_engine.py — Inspect runner and integration expectations
2026-12-13 14:41:46 RUN sed relcheck/engine.py; rg check_staged tests; git diff — Review hook isolation and legacy support
2026-12-13 14:42:22 EDIT tests/test_engine.py — Cover graph and script isolation
2026-12-13 14:42:22 EDIT tests/test_executable.py — Check legacy console encoding
2026-12-13 14:42:22 RUN python -m pytest -k staged_cases_and_encoding — Reproduce missing staged checks
2026-12-13 14:42:53 EDIT relcheck/engine.py — Use staged graph and checks
2026-12-13 14:42:53 EDIT relcheck/checks/executable.py — Request UTF-8 child output
2026-12-13 14:42:53 EDIT relcheck/cli.py — Correct graph help and fallback
2026-12-13 14:42:53 EDIT tests/test_engine.py — Match root package layout
2026-12-13 14:42:53 RUN python -m pytest tests/test_engine.py tests/test_executable.py — Verify staged hook and runner
2026-12-13 14:43:02 RUN git status; sed README.md docs/graph.md docs/merge.md; cat relcheck/report/human.py — Review documentation and migration report
2026-12-13 14:43:57 EDIT README.md — Clarify staged workflows and costs
2026-12-13 14:43:57 EDIT docs/graph.md — Document hooks and graph migration
2026-12-13 14:43:57 EDIT docs/merge.md — Record dev decisions and differences
2026-12-13 14:43:57 RUN python -m pytest -q — Check integrated suite
2026-12-13 14:44:06 RUN git diff --stat; git diff; rg; git ls-remote — Review integration before publishing
2026-12-13 14:44:14 RUN relcheck verify; relcheck calibrate; relcheck check --help — Confirm both public workflows
2026-12-13 14:44:40 RUN cat _agents/{merge_review,graph_migration}.md; rg SKILL.md — Check reviewer and compatibility findings
2026-12-13 14:44:40 EDIT tests/test_engine.py — Protect local and versioned graphs
2026-12-13 14:44:40 RUN python -m pytest -q; git diff --check — Confirm final integration tests
2026-12-13 14:44:50 RUN git add; git diff --cached; git rev-parse — Stage merge and integration adaptations
2026-12-13 14:45:19 RUN git ls-remote; git diff --cached --check — Verify both branch tips
2026-12-13 14:45:19 RUN git commit; git merge-base; git push origin HEAD:refs/heads/integration/relcheck-local — Publish tested integration only
2026-12-13 14:45:19 RUN GitHub Actions push status and logs — Verify cross-platform integration

Integrated dev f10707e. Resolved the README split, adopted the shared Python runner, and kept the removal of graph-wide Python discovery. The TOML dependency tracker remains in place. Addressed the staged snapshot issues from the review and retained legacy graph loading.

Local verification passed with 195 tests and 36 subtests, all three manifest relationships, and all three page-number fault cases. No model calls, changes to CI definitions or additions to the self-check manifest.
