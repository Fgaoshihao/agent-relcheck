# Relcheck design and plan

2026-12-12

## Goal and scope

Today's goal is a first runnable version of relcheck: a tool that tracks dependencies between sections of files and re-checks them when one side changes.

- **In scope:** full dependency detection (code and non-code files), change detection, running checks, triggers, feedback to the agent.
- **Out of scope today:** building the PDF reader demo. The group decides who takes that on.
- **Two core problems:** finding dependencies, and firing the right check in time. Two more follow from them: writing the checks themselves, and giving the agent useful feedback.

## Dependencies

A dependency is anything where changing one section may force a change in another. Examples: an import or a function call, a file path in code, an image embedded in a document, "pages start at 1", a doc describing what a function does, two language versions of the same text.

One pair of sections can have several dependencies at once. A call from `export.py` to `read_page` is one for the behaviour, and a manual describing the same function is another.

Every edge must carry a **kind**. It explains a failure to the agent and lets relcheck report which kinds of dependency break most often.

| Kind | Meaning |
| --- | --- |
| code | one piece of code imports or calls another |
| contract | two places share a rule, e.g. pages start at 1 |
| resource | code loads a file (template, image) |
| packaging | a config must include a file |
| config | code reads a key from a config or env file |
| schema | code and a data format or schema must match |
| test | a test covers a piece of code |
| generated | one file is produced from another |
| docs | text describes code or other text |
| translation | two language versions must say the same |
| duplicate | the same fact or value appears in two places |

## Graph data model

The graph has sections as nodes and edges between them; each edge runs one check, which records results.

![Graph data model](docs/img/data-model.png)

- **File:** a tracked file, its adapter, where its diffable view lives, and its baseline.
- **Section:** a line range in one view file, and nothing more. For Office files the view file is a normalised XML part, e.g. `.relcheck/mirror/report.docx/word/document.xml`, so every file type is addressed the same way. A Python symbol may name the range. Binary files are a single section. After each diff, `change` records what happened to it: same, shifted, or edited.
- **Edge:** links two sections. Several edges may link the same pair, e.g. one for the behaviour of a call and one for a doc that describes it. `state` is `stale` when an endpoint changed and the check hasn't run yet.
- **Check:** what runs when the edge fires, and whether a failure blocks a commit.
- **Result:** the outcome of one run, with the evidence the agent sees.

Stored as `.relcheck/graph.json`, for example:

```
{
  "sections": [
    {"id": "s1", "file": "pdf_pages.py", "lines": [10, 18], "symbol": "pdf_pages::read_page"},
    {"id": "s2", "file": "export.py", "lines": [12, 12]}
  ],
  "edges": [
    {"id": "e1", "from": "s2", "to": "s1", "kind": "code",
     "source": "human", "check": {"type": "static", "spec": "exists"}},
    {"id": "e2", "from": "s2", "to": "s1", "kind": "contract",
     "source": "human", "check": {"type": "executable", "spec": "pytest checks/test_export_page.py"}}
  ]
}
```

## Mirror and file adapters

The graph works on a diffable view of every file, while the original files stay untouched.

- **Manifest:** `.relcheck/index.json` lists every tracked file, its adapter, and where its diffable view lives.
- **Text files** (`.py`, `.md`, `.txt`, `.json`, `.yaml`, `.csv`, ...): read in place. No copies, links or `.ref` files.
- **Markup files** (`.html`, `.xml`, `.svg`): read in place when formatted; minified files get a pretty-printed view (one element per line) in the mirror.
- **Office files** (`.docx`, `.xlsx`, `.pptx`, and OpenDocument `.odt`, `.ods`): all are zip packages, so they share one adapter. Unpacked into a directory under `.relcheck/mirror/`, with every XML part normalised and media kept as is. In `.xlsx` the unit is one row per line; in `.pptx` one paragraph per line, per slide.
- **PDF:** text extracted per page into the mirror, one paragraph per line.
- **Images and other binaries:** whole-file nodes. If the bytes change, every edge to them fires.

```
.relcheck/
  index.json
  graph.json
  mirror/report.docx/
    word/document.xml     (normalised)
    word/footnotes.xml    (normalised)
    word/media/image1.png
```

**Normalising XML** makes a line diff show only real changes:

1. One paragraph (`<w:p>`) per line.
2. Strip Word's save IDs (`rsid` attributes), which change on every save.
3. Merge adjacent runs (`<w:r>`) that have the same formatting.

The `<w:drawing>` line that embeds an image gives the paragraph-to-image edge automatically.

## Change detection

Relcheck finds changed sections the way git does: it diffs the old and new version of each view and reads the changed line ranges.

**Baseline.** The old version is the last commit, HEAD (for the pre-commit hook, which looks at the staged content), or the last checked state (for checks after each edit). The last checked state is saved as git blobs: `git hash-object -w <file>` stores a file's content inside git without making a commit, identified by its hash.

**Diff output.** `git diff -U0` prints hunks with no context lines:

```
@@ -10,2 +10,5 @@
-old line 10
-old line 11
+new line 10
...
```

`-10,2 +10,5` means 2 old lines starting at line 10 became 5 new lines starting at line 10. Git finds these with the Myers algorithm, which keeps the longest run of unchanged lines.

**What happens to each edge endpoint:**

| Endpoint vs hunks | Action |
| --- | --- |
| overlaps a hunk, or touches its edge | the edge fires and its check runs |
| outside all hunks | nothing fires; its line range is shifted by the offset |
| its lines were deleted or moved away | flagged as an orphan for repair |
| binary file whose bytes changed | every edge to it fires |

So the diff produces an action per section before any check runs. A shifted section only gets its node updated and the work ends there; only an edited section makes its edges stale and runs their checks.

![State machine after a file change](docs/img/state-machine.png)

A saved file is diffed; same and shifted sections return to Synced without running anything. Edited sections make their edges stale and run their checks: a pass saves a new baseline, a fail reports to the agent, whose fix starts the cycle again. An LLM check that is unsure warns instead of failing.

**Orphan repair** tries three things in order:

1. **By code**: look for the symbol or the exact old text in the new file, e.g. the renamed function or the moved paragraph.
2. **By LLM**, when code finds nothing: the LLM gets the old section text and candidate sections from the new file and picks a match with a confidence.
3. **By a human** when neither recovers it with enough confidence: the orphan goes into the human report (see Reporting) and blocks the commit until resolved.

**Shifting** keeps ranges correct. In the example the file grew by 3 lines, so an untouched endpoint at old lines 40 to 45 is updated to lines 43 to 48.

## Edge discovery

Edges are found from Office XML or by an LLM, and agents and humans can add edges themselves.

- **Office files, via XML, no LLM needed.** Links *between* files give edges: external relationships (linked images and media, hyperlinks to project files, linked charts and workbooks, Excel external links) and Word `INCLUDETEXT` / `INCLUDEPICTURE` fields. Only targets that are tracked files in the repo count. Links inside one Office file are not tracked; the Office program keeps them consistent.
- **Non-code text, via LLM.** A cheap filter (shared terms or embeddings) picks likely pairs of sections, then the LLM confirms each and proposes a check. Comparing every pair would not scale.
- **Agents, via `relcheck link`.** When an agent writes a reference, it records the edge with `relcheck link <from> <to> --kind <kind>`. The command validates the endpoints and logs the change.

Found edges are stored in the graph, so nothing is rediscovered on every change. The LLM sits behind one small interface so each teammate can use whichever API they have. It is optional: with no provider configured, LLM discovery is skipped without errors, and an edge whose check is the LLM judge goes to the human report as "needs human".

## Checks

Each edge runs one check: static, executable or LLM judge.

**Code edges.** Python call relationships are not discovered automatically. Whoever knows about one adds it with `relcheck link`, with an executable check (the PDF demo: export page 2 must return page 2) or an LLM check. When the body of `read_page` changes, the diff hunk falls inside its line range, so every edge that touches it fires, whether or not the signature changed.

**Check types:**

| Type | Used for | Can block a commit |
| --- | --- | --- |
| static | paths exist, file included in package | yes |
| executable | behaviour, e.g. export page 2 returns page 2 | yes |
| LLM judge | docs, contracts with no test | only when confident; otherwise warns |

**Who writes the checks.** In order of trust:

1. A human writes the test.
2. The agent writes it when creating the edge, and it is reviewed.
3. Fallback: the LLM judge compares both sides, given the old and new text.

Relcheck's checks never reuse the independent evaluation tests (see AGENTS.md), so the agent is never shown the tests it is graded on.

## Triggers and feedback

Checks fire at two moments, and every failure tells the agent what broke and where to look.

- **After each edit:** the agent runs `relcheck check`, which diffs against the last checked state. Fast feedback while working.
- **Before each commit:** a git pre-commit hook runs the same check on the staged content (what will be committed) against the last commit, and blocks the commit on a failure. The safety net.

Results go to the agent and, when needed, to a human, as described under Reporting.

## Reporting

Relcheck writes two reports: a short one the agent acts on, and a fuller one for problems only a human can resolve.

|  | Agent report | Human report |
| --- | --- | --- |
| Contains | failed checks | orphans no one could repair, LLM checks below the confidence threshold, crashed checks |
| Goes to | terminal output of `relcheck check` and the hook; `--json` for tools | `.relcheck/reports/<timestamp>.md`, plus a one-line pointer in the terminal |
| Goal | the agent fixes the code itself | a person relinks, unlinks or accepts |

**Agent report.** One block per failed edge: what broke, where, expected vs actual, and a hint.

```
FAIL e2 [contract] export.py:12 -> pdf_pages.py:10-18 (read_page)
  expected: export of page 2 returns page 2 (Contents)
  actual:   returned page 3 (Chapter 1)
  check:    pytest checks/test_export_page.py
  hint:     read_page now counts from 1; export.py still subtracts 1

1 failed, 12 passed. Commit blocked.
```

**Human report.** A Markdown file with a summary, then one entry per open problem: what happened, why automatic repair failed, any candidates found, and the exact command to resolve it.

```
# Relcheck report, 2026-12-12 16:40

1 needs a human, 1 failed, 12 passed

## Needs a human

### Orphan: report.docx/word/document.xml lines 40-45
- Edge: e7 [docs] section "Page numbering" -> pdf_pages.py::read_page
- What happened: the section was deleted or rewritten
- Code repair: no matching text found
- LLM repair: best match lines 88-93, confidence 0.42 (needs 0.80)
- Resolve: relcheck relink e7 --from report.docx:88-93
           relcheck unlink e7
```

**Exit codes** let the hook and CI react: 0 all passed, 1 a check failed, 2 something needs a human. Both 1 and 2 block the commit.

## Platforms

Relcheck runs the same on macOS, Windows and Linux.

- **Pure Python** plus git; no shell scripts and no OS-specific tools.
- **Paths** handled with `pathlib` and stored repo-relative with forward slashes.
- **No symlinks**, which Windows restricts.
- **Line endings and encoding:** files are read as UTF-8 and CRLF is turned into LF before diffing, so Windows checkouts don't mark every line as changed.
- **Pre-commit hook:** a one-line shim that calls `python -m relcheck hook`; Git for Windows runs it with its bundled shell.
- **CI:** tests run on all three systems on every push.

## Code structure

Relcheck is one Python package with a `src/` layout; each part of the design is its own module, and `engine.py` runs the pipeline.

```
agent-relcheck/
  pyproject.toml           # entry point: relcheck = relcheck.cli:main
  src/relcheck/
    __main__.py            # python -m relcheck
    cli.py                 # init, check, link, unlink, relink, hook, report
    engine.py              # pipeline: views -> diff -> actions -> repair -> checks -> report
    model.py               # File, Section, Edge, Check, Result (dataclasses)
    store.py               # read/write .relcheck/graph.json + index.json
    git.py                 # git blobs, git diff -U0, hunk parsing
    diff.py                # hunks -> per-section action (same/shifted/edited/deleted)
    adapters/              # file -> diffable view
      text.py  markup.py  office.py  pdf.py  binary.py
    discovery/             # finding edges
      office_xml.py  llm.py
    repair/                # fixing orphans
      code.py  llm.py
    checks/                # running edge checks
      static.py  executable.py  llm_judge.py
    llm/
      client.py            # one small interface, providers plug in
    report/
      agent.py  human.py   # terminal/JSON and Markdown reports
    hook.py                # installs the pre-commit shim
  tests/
    fixtures/              # tiny sample repos, incl. a .docx
```

**Design rules**

- `model.py` has no dependencies; everything else imports from it, never the other way round.
- Adapters, discovery, repair and checks each share one small base interface, so a new file type or check type is one new file.
- git is called through `subprocess` in `git.py` only. XML and zip use the standard library; third-party packages are kept to a minimum (e.g. `pypdf` for PDFs).
- Every module has unit tests on the fixtures, run by the cross-platform CI.

**Executable checks** belong to the project being checked, not to relcheck. They live next to the graph in that project:

```
.relcheck/
  graph.json
  index.json
  checks/                 # committed, one file per edge
    e2_export_page.py
  mirror/                 # generated, gitignored
  state/                  # baselines, gitignored
  reports/                # gitignored
```

- An edge points to its check by path, e.g. `"spec": ".relcheck/checks/e2_export_page.py"`.
- A check is any command run from the repo root. Its exit code is 0 pass, 1 fail, 2 error, 3 needs human review (see Check result codes); it may print JSON with `expected` and `actual`, which goes into the report.
- Keeping checks out of the project's `tests/` stops a normal `pytest` run from picking them up and keeps them apart from the evaluation tests.
- `src/relcheck/checks/executable.py` is the relcheck code that runs them.

**Division of work**

- Graph and hooks: `model`, `store`, `git`, `diff`, `adapters`, `discovery`, `hook`
- Validation engine: `checks`, `llm`, `repair`, `report`, `engine`

`model.py` is agreed first, together, as the contract between both halves; after that both sides work in parallel on separate branches.

## Plan for today

Four steps, each ending in something that runs.

1. **Core:** graph store, manifest, mirror with text and `.docx` adapters, diff-to-edge mapping (fire, shift, orphan).
2. **Edge discovery:** `.docx` image and link edges, `relcheck link`, and LLM proposals for text.
3. **Checks and triggers:** static, executable and LLM-judge checks; failure reports; `relcheck check` and the pre-commit hook.
4. **Smoke test:** a small sample repo with one Python change (same signature, new behaviour; its edge is added with `relcheck link`) and one `.docx` change, run end to end.

## Decisions

Decisions made while designing relcheck, in one place.

**Scope**

- Relcheck runs on macOS, Windows and Linux, on Python 3.10 or newer.

**Graph**
- Edges link sections, not whole files
- A section is a line range in one view file
- binary files are a single section
- multiple edges may link the same two sections (e.g. the behaviour of a call and a doc that describes it).
- Every edge must carry a kind. There is no explicit/implicit label.

**Files and views**
- Text files are read in place; a manifest (`.relcheck/index.json`) records each file's adapter and view. No copies, symlinks or `.ref` files.
- Office files (`.docx`, `.xlsx`, `.pptx`, `.odt`, `.ods`) are unpacked into `.relcheck/mirror/<file>/` with normalised XML, not converted to plain text; media is kept. Each XML part is its own view file.
- Markup (`.html`, `.xml`, `.svg`) and PDF get their own adapters.

**Change detection**
- Changes are found with git-style diff hunks against a baseline: HEAD for the hook (checking the staged content), the last checked state (stored as git blobs) for `relcheck check`.
- The diff gives each section an action before any check runs: same (nothing), shifted (update line numbers only), edited (edges go stale, checks run), deleted (orphan).

**Edges, checks and repair**
- Edges are found by code (Office XML links to other files only) or by the LLM (optional); agents and humans add edges with `relcheck link`. Python call relationships are not discovered automatically.
- A code edge is checked by its behaviour (executable or LLM check); there is no signature check.
- Executable checks live in the checked project under `.relcheck/checks/` and never reuse the independent evaluation tests.
- Orphans are repaired by code first, then by the LLM, and otherwise go to a human.

**Reporting**
- Two reports: one for the agent (terminal, `--json`), one for humans (`.relcheck/reports/*.md`).
- Exit codes: 0 passed, 1 a check failed, 2 needs a human.
- The human report blocks commits only while it contains unresolved errors; warnings don't block.

**LLM**
- Exactly one LLM provider is used per setup: DeepSeek (DSH), Claude or OpenAI (Codex), through the HTTP API or the agent's CLI.
- The LLM reports a confidence between 0 and 1 for each verdict. `confidence_threshold` is user-configurable and defaults to 0.8. A failing LLM check blocks the commit only at or above the threshold; below it, it's a warning. The same threshold decides whether an LLM orphan repair is accepted.
- Configuration lives in `.relcheck/config.json`:

```json
{
  "llm": {
    "provider": "deepseek",
    "mode": "api",
    "model": "deepseek-chat",
    "confidence_threshold": 0.8
  }
}
```

**Code and process**
- One Python package with a `src/` layout; `model.py` is agreed first as the contract between both halves.
- Implementation is done by agent threads, using the cheapest suitable model per work package (see `deployment.md`).

### Comparison with the teammate's versions

#### Relationship graph format

We compared our version with the teammate's preliminary `relcheck-mvp` (one script, `relcheck.json`) and with the merged 0.4.0 on `integration/relcheck-local` (`relations.toml`).

| | Ours (`dev`) | Teammate's MVP / 0.4.0 |
| --- | --- | --- |
| Where relationships are stored | `.relcheck/graph.json`, sections are line ranges | `relcheck.json` (named markers in the code) or `relations.toml` |
| How a relationship is added | Found by code or LLM, or by hand with `relcheck link` | Written by hand only (`create` or editing the file) |
| Check types | Static, executable, and LLM judge | Always an executable script that prints expected and actual, or exits 0/1 |
| When no script exists | Falls back to the LLM judge, which blocks a commit only when confident | No fallback; the relationship needs a script |
| Commit hook | Checks changes against the last commit | Checks the staged snapshot, so a fix that is only in the working tree does not hide a bad commit |

**Decision.** We keep our version. The teammate's checks are simple and exact, which is a real strength, and we keep that style as our executable check. The reason we keep ours is the fallback: when nobody has written a script, an LLM check can still judge the relationship. That helps if the project's scope grows to documents, contracts and other files where a script is hard to write. The staged-snapshot hook is worth adopting later.

#### Office files and the LLM

- **Teammate's version:** manual. An Office file is tracked only when a person writes a checker and declares the relationship.
- **Ours:** automation on top of the same idea. Office files are always tracked (unpacked, normalised XML), and relationships to other files are discovered from the package itself, with no LLM: external relationships (`TargetMode="External"`), Word `INCLUDETEXT` / `INCLUDEPICTURE` fields and Excel `externalLinks`. An edge is added only when the target is a tracked file in the repo. Relationships inside one Office file (for example a paragraph and its embedded image) are not discovered, because the Office program already keeps them consistent. A person can still add any edge by hand and attach a script.
- **The LLM is optional.** With no provider configured, LLM discovery and the LLM judge are skipped silently. Office files are still tracked and the XML-discovered links are still found. Relationships between prose files are then not discovered automatically, and an edge whose check is the LLM judge (no script) is reported as "needs human" in the human report, like a script that exits 3.
- **Blocking.** Overall that is exit 2, so the commit is blocked until a person looks. The mapping is one constant, `NEEDS_HUMAN_BLOCKS` in `model.py`; set it to `False` to make "needs human" advisory (it also affects orphans and scripts that exit 3).

#### Check result codes

How a check script reports its own result, compared:

| | Ours (before) | Teammate's MVP | Teammate's 0.4.0 |
| --- | --- | --- | --- |
| Pass | exit 0 | exit 0 and printed `expected` equals `actual` | exit 0 |
| Fail | any non-zero | exit 0 and they differ | exit 1 |
| Crash or setup error | looked like a fail | exit non-zero or bad output (error) | exit 2, or an uncaught exception |
| Needs a person | not possible | not possible | exit 3 |

**Decision.** We adopt the 0.4.0 script codes, because they tell a crash apart from a real failure:

- **0** pass.
- **1** fail: the relationship does not hold. The script may print JSON with `expected` and `actual`.
- **2** error: the check itself broke. An uncaught exception in a `.py` script counts as 2, and so does any other unexpected code.
- **3** needs human review.

relcheck's own exit codes stay 0/1/2. A script's 1 gives overall 1 (agent report). A script's 2 or 3 gives overall 2, because 2 already means "needs a human", and the result goes into the human report. All of 1, 2 and 3 block the commit.

#### Commit hook

- **Before:** our hook ran `relcheck check` on the files in the working tree and compared them with the last state relcheck had checked. A fix that existed only in the working tree could let a bad staged change through, because the commit contains the staged files, not the working tree.
- **Teammate's version (`verify --staged`):** the hook reads the staged content from the git index and compares it with the last commit (HEAD). It checks exactly what is about to be committed.
- **Decision:** adopt the teammate's approach. The hook runs `relcheck check --staged`: it exports HEAD and the git index into a scratch directory, takes the baselines from HEAD, and runs the normal pipeline on the staged copy, so unstaged edits are never looked at. The plain `relcheck check` is unchanged and still compares the working tree with the last checked state.
- **State:** the graph and baselines are saved only when the staged check passes (the commit then goes ahead). A blocked commit leaves them at HEAD, so the next attempt compares against the same baseline.
- **Tested case:** a bad change is staged, the fix exists only in the working tree, and the commit is blocked.

#### Removed features

We drop three features, following the teammate's version (the first two) and because they no longer have a purpose (the third):

- **Signature checks** (the static check that compares calls with the definition's parameters). Compilers, type checkers and linters already do this, so relcheck adds little.
- **AST discovery of Python call relationships.** It created too many low-value relationships. Relationships are now added by hand (`relcheck link`) or found by the LLM.

What remains: the static `exists` check (a path must exist), Office XML discovery, LLM discovery, and executable and LLM checks. Python's `ast` module is still used for one small thing: to find a function's line range for `path::symbol` links and orphan repair.
- **The explicit/implicit label** on edges (the `nature` field). It only decided what discovery looked for and which check an edge got by default, and both jobs went away with the two removals above. The field is gone from the model, `graph.json`, the CLI (`--nature`), the reports and the diagrams. Old `graph.json` files that still have `nature` load fine; the key is ignored.
