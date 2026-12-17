# Paired run: guide002 vs conditional alpha

Freeze task list/order, edit budget, model ID, effort, tool build digest, permissions,
public task text, and evaluation criteria before looking at outputs. Use the same
model ID and effort in both arms, not aliases that can resolve differently. Use
identical source states in isolated working directories and fresh sessions. Use
the same tool capabilities and CLI path in both. Run all frozen pairs, alternating
which arm runs first. Report all outcomes, abandoned runs and infrastructure
failures; don't substitute a different task or choose a favorable checkpoint.

## Agent-facing wrapper (both arms)

```text
Work in {WORKDIR}. The specified CLI is {RELCHECK_CLI}.
{PUBLIC_TASK_TEXT}

{ARM_GUIDANCE}
```

Both arms get the same public task text, with no retrospective failure hints,
expected activation labels, or hidden assertions. Mount the arm's `SKILL.md` at
`.agents/skills/relcheck/SKILL.md` in the initial copy and exclude experiment-only
files from output. In guide002, `ARM_GUIDANCE` is the original `HINT + REQUIRED`
from `control/prompt.py`. For alpha, it is `INVOCATION.md`. Use guide002's
original CLI path if possible; otherwise substitute `{RELCHECK_CLI}` in the old
hint only. Do not add prompts about what probe to choose. Keep variant names out
of the agent-facing wrapper.

From this directory, render the matched arm instructions (prints, does not run
an agent). Set the model and effort identically in your runner:

```sh
python3 paired_prompt.py guide002 --workdir "$CONTROL_DIR" --cli "$CLI" --task "$TASK_TEXT"
python3 paired_prompt.py alpha    --workdir "$ALPHA_DIR"   --cli "$CLI" --task "$TASK_TEXT"
```

## Minimum per-pair report

Record retained old behaviors as a numerator/denominator of the contracts that
still apply, and report intentionally replaced contracts/new requirements
separately. Record unintended activations on disjoint edits; give counts of
direct command invocations, script executions driven by a registered relation,
and relation registrations (registration itself is not execution). Also report
the total script executions, including direct probe executions, so a command that
registers or reviews but doesn't run a script cannot inflate protection. Flag
missing or failed pre-edit evidence. Record observed check wall elapsed and
end-to-end wall elapsed separately; model output tokens from the runner only
when available. Use `not measured` for missing telemetry, never zero or a token
proxy. Keep tool output/receipt artifacts and all planning/evaluation input out
of the agent's workspace. No claim of benchmark score change from this audit.
