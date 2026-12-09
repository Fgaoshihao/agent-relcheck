# AGENTS.md

  ## Project

  Relcheck helps coding agents catch broken relationships between files. When a file changes, relcheck runs the checks associated with that file and reports any failures so the agent can act on them.

  The first milestone is the PDF page-numbering demo. Preview and export must each return the page the user requested. If export returns page 1 when the user requests page 2, the check should identify the failing caller and report the expected and actual pages.

  ## Working in this repo

  - Read the README and the relevant code before editing.
  - Keep changes scoped to the current task and preserve existing behavior elsewhere.
  - Follow existing project conventions and update the documentation when a change affects setup or usage.

  ## Roles

  ### Implementer

  - Make the assigned change and record the work in your agent log.
  - Verify changes at meaningful checkpoints. For behavior changes, run a focused check once the implementation is ready for review, where practical.
  - Hand off the diff and your log with a brief summary of what changed, what you verified, and what still needs testing or review.

  ### Reviewer

  - Read the task scope, acceptance criteria, diff, and relevant agent logs.
  - Look for incorrect behavior, missed dependencies, regressions, and changes outside the task scope. Use the diff to confirm what changed and check verification claims against the recorded commands and available results.
  - Record findings in your own log and report them with the affected file or log entry, the likely impact, and any suggested fix. Distinguish confirmed defects from gaps in evidence.
  - Leave fixes to the implementer unless you are explicitly assigned to make them.

  ## Task workflow

  - Use the agent name and role assigned for this session. Create or append to `_agents/<name>.md`.
  - Whenever you receive a new task, append a new task section to your log before working on it. Record the deliverable, expected observable behavior, scope, and acceptance criteria. Record the task’s actions under that section.
  - Log files deliberately read or modified and commands run for the task. Record a bulk search or test run as one command instead of listing every file it touches. Skip reads and writes of the log itself.
  - Record any human direction that changes the plan or scope.

  ### Task log template

      ## YYYY-MM-DD HH:mm:ss — <task title>
      
      - **Deliverable:** What you will produce.
      - **Expected behavior:** What the user should be able to observe.
      - **Scope:** Which parts of the project the task covers.
      - **Acceptance criteria:** How you will determine whether the task is complete.
      
      ### Actions
      
      YYYY-MM-DD HH:mm:ss READ README.md — Review setup instructions

  ### Action log format

  Use one line per action in the format `YYYY-MM-DD HH:mm:ss ACTION TARGET — purpose`. Use `READ`, `EDIT`, `CREATE`, or `RUN`. For file actions, use a repo-relative path as the target. For `RUN`, use the command. Keep the purpose to five words or fewer.

  - `2026-12-09 20:42:11 READ README.md — Review setup instructions`
  - `2026-12-09 20:44:03 EDIT src/relcheck.py — Report failed relationship`
  - `2026-12-09 20:45:21 RUN pytest tests/test_relcheck.py — Verify failure output`

  ## Independent evaluation

  The testing owner maintains the independent evaluation suite. Keep that suite out of the feedback relcheck gives the agent during experiments.