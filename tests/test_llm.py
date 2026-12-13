import io
import json
import subprocess
import urllib.error
from pathlib import Path

import pytest

from relcheck.checks.base import CheckContext
from relcheck.checks.llm_judge import LLMJudgeRunner
from relcheck.llm import providers
from relcheck.llm.client import LLMClient, Verdict, get_client, parse_verdict
from relcheck.llm.providers import ApiClient, CliClient, LLMError
from relcheck.model import (Check, CheckType, Config, Edge, Kind, LLMConfig, Section,
                            Source, Status)


class FakeResp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): pass


def fake_urlopen(captured, reply):
    def f(req, timeout=None):
        captured["url"] = req.full_url
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        captured["body"] = json.loads(req.data)
        return FakeResp(json.dumps(reply).encode())
    return f


def test_parse_verdict_variants():
    assert parse_verdict('{"ok": false, "confidence": 0.9, "explanation": "x"}') == Verdict(False, 0.9, "x")
    v = parse_verdict('Sure!\n```json\n{"ok": true, "confidence": 2}\n```')
    assert v.ok and v.confidence == 1.0
    assert parse_verdict('{"ok": "yes"}').ok
    with pytest.raises(ValueError):
        parse_verdict("no idea")


def test_get_client_errors():
    with pytest.raises(ValueError):
        get_client(LLMConfig())
    with pytest.raises(ValueError):
        get_client(LLMConfig(provider="deepseek", mode="cli"))
    with pytest.raises(ValueError):
        get_client(LLMConfig(provider="claude", mode="grpc"))


@pytest.mark.parametrize("provider,host,env", [
    ("deepseek", "api.deepseek.com/chat/completions", "DEEPSEEK_API_KEY"),
    ("openai", "api.openai.com/v1/chat/completions", "OPENAI_API_KEY"),
])
def test_openai_style_api(monkeypatch, provider, host, env):
    cap = {}
    monkeypatch.setenv(env, "k")
    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen(
        cap, {"choices": [{"message": {"content": '{"ok": false, "confidence": 0.95, "explanation": "bad"}'}}]}))
    c = get_client(LLMConfig(provider=provider))
    v = c.judge("q", "e")
    assert v == Verdict(False, 0.95, "bad")
    assert cap["url"].endswith(host)
    assert cap["headers"]["authorization"] == "Bearer k"
    assert cap["body"]["messages"][0]["role"] == "system"


def test_claude_api(monkeypatch):
    cap = {}
    monkeypatch.setenv("MY_KEY", "k")
    monkeypatch.setattr(providers.urllib.request, "urlopen",
                        fake_urlopen(cap, {"content": [{"type": "text", "text": "hello"}]}))
    c = get_client(LLMConfig(provider="claude", model="m", options={"api_key_env": "MY_KEY"}))
    assert c.complete("p", system="s") == "hello"
    assert cap["url"] == "https://api.anthropic.com/v1/messages"
    assert cap["headers"]["x-api-key"] == "k" and cap["body"]["system"] == "s"
    assert cap["body"]["model"] == "m"


def test_api_errors(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(LLMError, match="DEEPSEEK_API_KEY"):
        get_client(LLMConfig(provider="deepseek")).complete("p")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")

    def boom(req, timeout=None):
        raise urllib.error.URLError("down")
    monkeypatch.setattr(providers.urllib.request, "urlopen", boom)
    with pytest.raises(LLMError):
        get_client(LLMConfig(provider="deepseek")).complete("p")


@pytest.mark.parametrize("provider,argv0,second", [("claude", "claude", "-p"), ("openai", "codex", "exec")])
def test_cli(monkeypatch, provider, argv0, second):
    seen = {}

    def run(argv, **kw):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, stdout=" out \n", stderr="")
    monkeypatch.setattr(providers.subprocess, "run", run)
    c = get_client(LLMConfig(provider=provider, mode="cli"))
    assert isinstance(c, CliClient)
    assert c.complete("p", system="s") == "out"
    assert seen["argv"][:2] == [argv0, second] and seen["argv"][-1] == "s\n\np"


def test_cli_failure(monkeypatch):
    monkeypatch.setattr(providers.subprocess, "run",
                        lambda argv, **kw: subprocess.CompletedProcess(argv, 3, stdout="", stderr="no"))
    with pytest.raises(LLMError):
        get_client(LLMConfig(provider="claude", mode="cli")).complete("p")


def test_judge_retries_once():
    replies = iter(["garbage", '{"ok": true, "confidence": 0.7}'])

    class C(providers.BaseClient):
        def complete(self, prompt, system=""):
            return next(replies)
    assert C().judge("q", "e") == Verdict(True, 0.7, "")


class FakeClient(LLMClient):
    def __init__(self, v=None, exc=None): self.v, self.exc, self.last = v, exc, None
    def complete(self, prompt, system=""): return ""
    def judge(self, question, evidence):
        self.last = (question, evidence)
        if self.exc: raise self.exc
        return self.v


def _ctx(threshold=0.8):
    s = Section("a", "x.py", (1, 2)); t = Section("b", "y.md", (1, 2))
    return CheckContext(Path("."), Config(LLMConfig(confidence_threshold=threshold)), s, t,
                        {"a": "old a", "b": "old b"}, {"a": "new a", "b": "new b"})


EDGE = Edge("e1", "a", "b", Kind.CONTRACT, Source.LLM,
            Check(CheckType.LLM, "pages start at 1"))


@pytest.mark.parametrize("v,status", [
    (Verdict(True, 0.2), Status.PASS),
    (Verdict(False, 0.9), Status.FAIL),
    (Verdict(False, 0.8), Status.FAIL),
    (Verdict(False, 0.5), Status.WARN),
])
def test_judge_runner_status(v, status):
    fc = FakeClient(v)
    r = LLMJudgeRunner(fc).run(EDGE, _ctx())
    assert r.status is status and r.confidence == v.confidence and r.edge_id == "e1"
    assert "pages start at 1" in fc.last[0] and "new b" in fc.last[1] and "old a" in fc.last[1]


def test_judge_runner_threshold_configurable():
    assert LLMJudgeRunner(FakeClient(Verdict(False, 0.5))).run(EDGE, _ctx(0.4)).status is Status.FAIL


def test_judge_runner_crash_is_error():
    assert LLMJudgeRunner(FakeClient(exc=LLMError("x"))).run(EDGE, _ctx()).status is Status.ERROR
    # a configured but unbuildable provider is ERROR too, not an exception
    ctx = _ctx()
    ctx.config.llm.provider = "nonsense"
    assert LLMJudgeRunner().run(EDGE, ctx).status is Status.ERROR


def test_judge_runner_without_llm_needs_human():
    r = LLMJudgeRunner().run(EDGE, _ctx())
    assert r.status is Status.NEEDS_HUMAN and "No LLM" in r.message
    assert "pages start at 1" in r.hint
