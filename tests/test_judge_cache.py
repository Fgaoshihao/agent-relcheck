"""Run the real graph and staged pipeline without contacting any model."""
from __future__ import annotations

import json
import subprocess

import pytest

from relcheck.cli import main
from relcheck.engine import Engine
from relcheck.llm import cache, client, providers
from relcheck.llm.client import BaseClient, Verdict
from relcheck.model import EdgeState, Status


class Recorded(BaseClient):
    def __init__(self, model="a"):
        self.model = model
        self.calls = 0
        self.reply = '{"ok":false,"confidence":0.9,"explanation":"out of sync"}'

    def judge_cache_identity(self):
        return ("recorded", self.model)

    def complete(self, prompt, system=""):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "x.py").write_text("COUNT = 1\n")
    (tmp_path / "doc.md").write_text("One\n")
    eng = Engine(tmp_path)
    eng.init(discover=False)
    eng.link("x.py", "doc.md", "contract", "llm", "Keep the count consistent")
    graph = eng.store.load_graph()
    graph.edges[0].state = EdgeState.STALE
    eng.store.save_graph(graph)
    return tmp_path


def test_repeated_failure_stays_blocking_with_new_engine(repo):
    model = Recorded()
    first = Engine(repo, client=model).check()
    second = Engine(repo, client=model).check()
    assert first.exit_code == second.exit_code == 1
    assert first.results[0].evidence["judge_cache"] == "miss"
    assert second.results[0].message == first.results[0].message
    assert json.loads(second.json_text())[0]["judge_cache"] == "hit"
    assert "Reused LLM verdicts: 1" in second.agent_text()
    assert model.calls == 1
    data = cache.JudgeCache(repo).path.read_bytes()
    assert b"COUNT = 1" not in data and b"Keep the count consistent" not in data


def test_staged_snapshot_and_worktree_cache_use_exact_evidence(repo):
    model = Recorded()
    eng = Engine(repo, client=model)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    assert eng.check_staged().exit_code == 1
    (repo / "x.py").write_text("COUNT = 7\n")
    assert eng.check_staged().exit_code == 1
    assert model.calls == 1
    assert eng.check().exit_code == 1
    assert model.calls == 2
    # The next check compares 7 -> 7 instead of 1 -> 7.
    assert eng.check().exit_code == 1
    assert eng.check().exit_code == 1
    assert model.calls == 3
    assert eng.check_staged(refresh_judgments=True).exit_code == 1
    assert model.calls == 4


def test_threshold_and_blocking_policy_reapplied(repo):
    model = Recorded()
    eng = Engine(repo, client=model)
    assert eng.check().exit_code == 1
    cfg = eng.config()
    cfg.llm.confidence_threshold = 0.95
    eng.store.save_config(cfg)
    run = eng.check()
    assert run.exit_code == 0
    assert run.results[0].status is Status.WARN
    assert model.calls == 1


def test_request_identity_refresh_and_bounded_eviction(repo, monkeypatch):
    model = Recorded()
    db = cache.JudgeCache(repo)
    monkeypatch.setattr(cache, "MAX_ENTRIES", 2)
    assert db.judge(model, "rule", "before")[1] == "miss"
    assert db.judge(model, "rule2", "before")[1] == "miss"
    assert db.judge(model, "rule2", "after")[1] == "miss"
    assert db.judge(model, "rule", "before")[1] == "miss"
    model.model = "b"
    assert db.judge(model, "rule", "before")[1] == "miss"
    monkeypatch.setattr(client, "JUDGE_SYSTEM", "other system")
    assert db.judge(model, "rule", "before")[1] == "miss"
    model.reply = '{"ok":true,"confidence":0.9}'
    assert db.judge(model, "rule", "before", refresh=True)[1] == "refresh"
    assert db.judge(model, "rule", "before") == (Verdict(True, 0.9), "hit")
    assert model.calls == 7


@pytest.mark.parametrize("bad", [ValueError("timeout"), '{"ok":[]}', '{"ok":"maybe"}',
                                 '{"ok":false,"confidence":"NaN"}', 'invalid'])
def test_errors_are_never_memoized(repo, bad):
    model = Recorded()
    model.reply = bad
    eng = Engine(repo, client=model)
    assert eng.check().results[0].status is Status.ERROR
    model.reply = '{"ok":true,"confidence":0.94}'
    assert eng.check().results[0].status is Status.PASS
    assert model.calls >= 2


def test_unavailable_cache_falls_back_to_judging(repo):
    model = Recorded()
    cache.JudgeCache(repo).path.write_bytes(b"not a database")
    for _ in range(2):
        assert Engine(repo, client=model).check().exit_code == 1
    assert model.calls == 2


def test_provider_settings_and_cli_refresh(repo, monkeypatch, capsys):
    seen = []
    def complete(self, prompt, system=""):
        seen.append(self.model)
        return '{"ok":false,"confidence":1}'

    monkeypatch.setattr(providers.CliClient, "complete", complete)
    eng = Engine(repo)
    cfg = eng.config()
    cfg.llm.provider, cfg.llm.mode, cfg.llm.model = "openai", "cli", "one"
    eng.store.save_config(cfg)
    assert eng.check().exit_code == 1
    assert eng.check().exit_code == 1
    cfg.llm.model = "two"
    eng.store.save_config(cfg)
    assert eng.check().exit_code == 1
    assert main(["-C", str(repo), "check", "--json", "--refresh-judgments"]) == 1
    assert json.loads(capsys.readouterr().out)[0]["judge_cache"] == "refresh"
    cfg.llm.options["judge_cache"] = False
    eng.store.save_config(cfg)
    assert eng.check().results[0].evidence["judge_cache"] == "disabled"
    assert seen == ["one", "two", "two", "two"]
