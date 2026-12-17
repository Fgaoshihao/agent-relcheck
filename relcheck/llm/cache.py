"""Worktree-local cache of LLM verdicts. Never cache final policy decisions."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from functools import cached_property
from pathlib import Path

from relcheck import git
from relcheck.llm import client as llm

MAX_ENTRIES = 256


class JudgeCache:
    def __init__(self, root: Path):
        self.root = root

    @cached_property
    def path(self) -> Path:
        # The staged checkout is disposable and its tracked files are not trusted
        # to supply cached passes. Only use the caller's private Git directory.
        return git.metadata_dir(self.root) / "relcheck-judgments.sqlite3"

    def _read(self, key: str) -> llm.Verdict | None:
        try:
            if not self.path.is_file():
                return None
            with closing(sqlite3.connect(self.path, timeout=0.2)) as db:
                row = db.execute("SELECT verdict FROM judgments WHERE key=?", (key,)).fetchone()
            if row:
                return llm.validate_verdict(llm.Verdict(**json.loads(row[0])))
        except (OSError, git.GitError, sqlite3.Error, TypeError, ValueError, OverflowError):
            # A missing, unreadable or corrupt entry always means a real check.
            pass
        return None

    def _write(self, key: str, verdict: llm.Verdict) -> None:
        try:
            with closing(sqlite3.connect(self.path, timeout=0.2)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS judgments "
                           "(key TEXT UNIQUE NOT NULL, verdict TEXT NOT NULL)")
                db.execute("INSERT OR REPLACE INTO judgments VALUES (?, ?)",
                           (key, json.dumps(asdict(verdict))))
                db.execute("DELETE FROM judgments WHERE rowid IN "
                           "(SELECT rowid FROM judgments ORDER BY rowid DESC LIMIT -1 OFFSET ?)",
                           (MAX_ENTRIES,))
        except (OSError, git.GitError, sqlite3.Error):
            pass  # No write access must not change a successful model response.

    def judge(self, client: llm.LLMClient, question: str, evidence: str, *,
              refresh: bool = False) -> tuple[llm.Verdict, str]:
        identify = getattr(client, "judge_cache_identity", None)
        identity = identify() if identify else None
        if not identity:
            return llm.validate_verdict(client.judge(question, evidence)), "disabled"
        payload = ["v1", identity, llm.JUDGE_SYSTEM, llm.judge_prompt(question, evidence)]
        key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        if not refresh:
            verdict = self._read(key)
            if verdict is not None:
                return verdict, "hit"
        verdict = llm.validate_verdict(client.judge(question, evidence))
        self._write(key, verdict)
        return verdict, "refresh" if refresh else "miss"
