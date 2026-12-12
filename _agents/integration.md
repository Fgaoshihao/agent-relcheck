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
