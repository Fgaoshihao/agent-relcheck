# Balanced candidate: matched test plan

One additional instruction, shared invocation, unchanged verifier: check one
specified but uncovered rejection or limit at a changed public interface in the
existing acceptance batch. If the interface has no specified boundary, or the
batch covers it already, do nothing extra. No speculative error contract, new
test suite, mandatory write, or additional tool command is prescribed.

Test balanced vs frozen frugal with the same settings, identical isolated seed
states, public tasks, CLI access/build and exact model/effort. Use fresh solver
sessions and prefreeze order, budget, samples, repetitions and outcome labels.
Keep evaluator and case labels outside the solver trees. Include both a task
with a stated but potentially uncovered boundary and a task where one is absent
or already checked. Do not replace failures or choose best runs.

Measure still-applicable old cases and families retained out of the same
pre-edit green denominator; grade new mainline and boundary cases/families
separately; treat intentional replacements as new expectations. Log extra
probe/script executions, CLI child cases, retries, tool-only calls, test writes,
documented status/output checks, check wall time and entire run wall time.
Separate solver and evaluator costs; report model input/output tokens only when
exposed, otherwise not measured. Additional text is not actual token usage.

Support adoption only if balanced catches an additional specified boundary
failure with no old/mainline loss, no additional outer check invocation or
test-only write in the inapplicable/already covered control, and no repeated
process penalty. An extra child case in an applicable batch is a real cost;
report it even if round trips are unchanged. If timings are inconclusive, do not
claim faster execution. A small pilot is not a general benchmark.

Reproduce local text counts with `python3 footprint.py` (cached o200k_base) and
verify all frozen files with `sha256sum -c SHA256SUMS`. Plan only, no solver run.
