"""One provider per setup: DeepSeek (DSH), Claude, or OpenAI (Codex), via HTTP API or CLI.

Standard library only. Config keys under `llm` (besides provider/mode/model/threshold),
all optional: `api_key_env`, `base_url`, `command` (CLI executable), `timeout` (seconds).
"""
from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request

from relcheck.llm.client import BaseClient, LLMClient
from relcheck.model import LLMConfig

DEFAULT_TIMEOUT = 120.0

# provider -> (base_url, api key env var, default model)
API_DEFAULTS = {
    "deepseek": ("https://api.deepseek.com", "DEEPSEEK_API_KEY", "deepseek-chat"),
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4o-mini"),
    "claude": ("https://api.anthropic.com", "ANTHROPIC_API_KEY", "claude-haiku-5-5"),
}
# provider -> default CLI executable (DeepSeek has no CLI of its own)
CLI_DEFAULTS = {"claude": "claude", "openai": "codex"}


class LLMError(RuntimeError):
    """Provider call failed (network, HTTP status, missing key, bad reply)."""


def _post_json(url: str, headers: dict, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300] if hasattr(e, "read") else ""
        raise LLMError(f"HTTP {e.code} from {url}: {detail}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise LLMError(f"request to {url} failed: {e}") from e


class ApiClient(BaseClient):
    def __init__(self, provider: str, config: LLMConfig):
        base, key_env, default_model = API_DEFAULTS[provider]
        opts = config.options
        self.provider = provider
        self.base_url = str(opts.get("base_url", base)).rstrip("/")
        self.model = config.model or default_model
        self.timeout = float(opts.get("timeout", DEFAULT_TIMEOUT))
        env = str(opts.get("api_key_env", key_env))
        self.api_key = os.environ.get(env, "")
        self.key_env = env

    def judge_cache_identity(self) -> tuple[str, ...] | None:
        if not self.api_key:
            return None
        return ("api", self.provider, self.base_url, self.model, self.key_env)

    def complete(self, prompt: str, system: str = "") -> str:
        if not self.api_key:
            raise LLMError(f"environment variable {self.key_env} is not set")
        if self.provider == "claude":
            body = {"model": self.model, "max_tokens": 1024,
                    "messages": [{"role": "user", "content": prompt}]}
            if system:
                body["system"] = system
            data = _post_json(self.base_url + "/v1/messages",
                              {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
                              body, self.timeout)
            try:
                return "".join(b.get("text", "") for b in data["content"])
            except (KeyError, TypeError) as e:
                raise LLMError(f"unexpected reply: {str(data)[:200]}") from e
        messages = ([{"role": "system", "content": system}] if system else []) + \
                   [{"role": "user", "content": prompt}]
        data = _post_json(self.base_url + "/chat/completions",
                          {"Authorization": f"Bearer {self.api_key}"},
                          {"model": self.model, "messages": messages, "temperature": 0},
                          self.timeout)
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"unexpected reply: {str(data)[:200]}") from e


class CliClient(BaseClient):
    """`claude -p <prompt>` or `codex exec <prompt>`; the system text is prepended."""

    def __init__(self, provider: str, config: LLMConfig):
        opts = config.options
        self.provider = provider
        self.command = str(opts.get("command", CLI_DEFAULTS[provider]))
        self.model = config.model
        self.timeout = float(opts.get("timeout", DEFAULT_TIMEOUT))

    def judge_cache_identity(self) -> tuple[str, ...] | None:
        # A CLI's implicit default can change without a config file edit.
        if not self.model:
            return None
        return ("cli", self.provider, self.command, self.model)

    def complete(self, prompt: str, system: str = "") -> str:
        full = f"{system}\n\n{prompt}" if system else prompt
        if self.provider == "claude":
            argv = [self.command, "-p"] + (["--model", self.model] if self.model else []) + [full]
        else:
            argv = [self.command, "exec"] + (["--model", self.model] if self.model else []) + [full]
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise LLMError(f"running {self.command} failed: {e}") from e
        if proc.returncode != 0:
            raise LLMError(f"{self.command} exited {proc.returncode}: {proc.stderr.strip()[:300]}")
        return proc.stdout.strip()


def build_client(config: LLMConfig) -> LLMClient:
    provider = (config.provider or "").strip().lower()
    if provider not in API_DEFAULTS:
        raise ValueError(
            f"llm.provider must be one of deepseek, claude, openai (got {config.provider!r}); "
            "set it in .relcheck/config.json")
    if config.mode == "api":
        return ApiClient(provider, config)
    if config.mode == "cli":
        if provider not in CLI_DEFAULTS:
            raise ValueError(f"provider {provider!r} has no CLI mode; use mode \"api\"")
        return CliClient(provider, config)
    raise ValueError(f"llm.mode must be 'api' or 'cli' (got {config.mode!r})")
