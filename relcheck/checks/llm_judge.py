"""LLM judge check: compare both sides of an edge and report PASS / FAIL / WARN."""
from __future__ import annotations

from relcheck.checks.base import CheckContext, CheckRunner
from relcheck.llm.cache import JudgeCache
from relcheck.llm.client import LLMClient, get_client, validate_verdict
from relcheck.model import Edge, Result, Status


class LLMJudgeRunner(CheckRunner):
    def __init__(self, client: LLMClient | None = None, *, cache: JudgeCache | None = None,
                 refresh: bool = False):
        self._cache = cache
        self._refresh = refresh
        self._client = client  # injectable for tests; otherwise built from config

    def run(self, edge: Edge, ctx: CheckContext) -> Result:
        spec = edge.check.spec
        if self._client is None and not ctx.config.llm.provider:
            # LLM is optional: with no provider the judge cannot run, so a person decides.
            return Result(edge.id, Status.NEEDS_HUMAN,
                          "No LLM is configured, so this relationship was not judged. "
                          "Review it by hand, or set `llm.provider` in .relcheck/config.json.",
                          check=spec,
                          hint=f"Rule to verify: {spec}")
        try:
            client = self._client or get_client(ctx.config.llm)
            f, t = edge.from_, edge.to
            evidence = (
                f"Relationship kind: {edge.kind.value}\n\n"
                f"== Source section {f} (old) ==\n{ctx.old_text.get(f, '')}\n\n"
                f"== Source section {f} (new) ==\n{ctx.new_text.get(f, '')}\n\n"
                f"== Target section {t} (old) ==\n{ctx.old_text.get(t, '')}\n\n"
                f"== Target section {t} (new) ==\n{ctx.new_text.get(t, '')}\n")
            question = (f"{spec}\n\nAfter the change, are the source and target sections "
                        "still consistent with each other under this rule?")
            if ctx.config.llm.options.get("judge_cache", True) is True:
                cache = self._cache or JudgeCache(ctx.repo_root)
                v, source = cache.judge(client, question, evidence, refresh=self._refresh)
            else:
                v, source = validate_verdict(client.judge(question, evidence)), "disabled"
        except Exception as e:  # must not raise: a crash becomes ERROR
            return Result(edge.id, Status.ERROR, f"LLM check crashed: {e}", check=spec)
        if v.ok:
            status = Status.PASS
        elif v.confidence >= ctx.config.llm.confidence_threshold:
            status = Status.FAIL
        else:
            status = Status.WARN
        msg = v.explanation
        if status is Status.WARN:
            msg = (f"unsure (confidence {v.confidence:.2f} < "
                   f"{ctx.config.llm.confidence_threshold:.2f}): {v.explanation}")
        return Result(edge.id, status, msg, check=spec, confidence=v.confidence,
                      hint=v.explanation if status is Status.FAIL else "",
                      evidence={"judge_cache": source})
