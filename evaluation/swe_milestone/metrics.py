"""Summarize Codex CLI events, never storing command text or model output.

turn.completed counters accumulate across resumes. This measures only what
Codex reports on stdout, which can exclude separate context-compaction costs.
"""
from __future__ import annotations

import math
import re
import shlex
from collections import Counter
from typing import Iterable

_COUNTERS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
_TOOLS = {"command_execution", "file_change", "mcp_tool_call", "collab_tool_call",
          "web_search", "tool_call"}
_OPERATIONS = {"create", "verify", "update", "remove", "delete", "list", "setup",
               "init", "check", "link", "unlink", "relink", "hook", "report"}


def _operations(command, depth=0):
    """Count explicit CLI requests in shell commands, not mentions in prose.

    This counts requested invocations (including conditional branches).
    A shell or hook may run more or fewer commands than are visible here.
    """
    if depth > 2 or not isinstance(command, str):
        return
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|\n")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return
    words = []
    for token in tokens + [";"]:
        if not re.fullmatch(r"[;&|\n]+", token):
            words.append(token)
            continue
        while words and (words[0] in {"env", "command", "exec"} or
                         re.match(r"^[A-Za-z_]\w*=", words[0])):
            words.pop(0)
        if not words:
            continue
        program = words[0].rsplit("/", 1)[-1]
        args, words = words[1:], []
        if program in {"sh", "bash", "zsh", "dash"}:
            if len(args) >= 2 and args[0].startswith("-") and "c" in args[0]:
                yield from _operations(args[1], depth + 1)
            continue
        if re.fullmatch(r"python[\d.]*", program) and args[:2] == ["-m", "relcheck"]:
            args = args[2:]
        elif program != "relcheck":
            continue
        if args[:1] == ["-C"]:
            args = args[2:]
        op = args[0] if args else "--help"
        yield op if op in _OPERATIONS else "help" if op in {"-h", "--help"} else "other"


def _usage(raw, errors):
    """Never invent missing detail counts or count cached/reasoning tokens twice."""
    raw = raw if isinstance(raw, dict) else {}
    result = {}
    for field in _COUNTERS:
        value = raw.get(field)
        if type(value) is not int or value < 0:
            if value is not None:
                errors.add("invalid_usage")
            value = None
        result[field] = value
    for detail, total in (("cached_input_tokens", "input_tokens"),
                          ("reasoning_output_tokens", "output_tokens")):
        if result[detail] is not None and result[total] is not None and result[detail] > result[total]:
            errors.add("invalid_usage")
            result[detail] = None
    return result


def validate_rates(rates):
    """Validate before launching the agent. Values are USD per million tokens."""
    if rates is None:
        return None
    if (not isinstance(rates, dict) or set(rates) != {"input", "cached_input", "output"}
            or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0
                   for v in rates.values())):
        raise ValueError("Expected nonnegative USD per million for input, cached_input and output")
    return dict(rates)


def summarize(events: Iterable[dict], *, rates=None, allow_rotation=False) -> dict:
    """Read append-only CLI events. Only fixed keys leave this function.

    complete covers the event stream and required usage. usage_complete covers
    billing counters. reasoning_output_tokens is optional and included in output.
    Tool failures are observed failures, not automatic disqualification.
    """
    rates = validate_rates(rates)
    errors = set()
    turns = item_errors = reconnects = 0
    last_kind = None
    cli = {}
    current_thread = None
    by_thread = {}
    threads = set()
    pending, completed = {}, set()
    tools, operations = Counter(), Counter()
    failures = 0

    for index, event in enumerate(events):
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            errors.add("invalid_event")
            continue
        kind = event["type"]
        last_kind = kind
        if kind == "thread.started":
            if isinstance(event.get("thread_id"), str) and event["thread_id"]:
                current_thread = event["thread_id"]
                threads.add(current_thread)
            else:
                errors.add("invalid_thread")
        elif kind == "turn.completed":
            turns += 1
            usage = _usage(event.get("usage"), errors)
            previous = by_thread.get(current_thread, {})
            if any(v is not None and previous.get(k) is not None and v < previous[k] for k, v in usage.items()):
                errors.add("counter_reset")
            cli = usage
            by_thread[current_thread] = usage
        elif (kind == "error" and isinstance(event.get("message"), str)
              and event["message"].startswith("Reconnecting...")):
            # Codex logs temporary transport interruptions as errors. Preserve
            # their count. A missing final turn.completed still fails below.
            reconnects += 1
        elif kind in ("turn.failed", "error"):
            errors.add(kind)
        elif kind in ("item.started", "item.completed"):
            item = event.get("item")
            if not isinstance(item, dict) or not isinstance(item.get("type"), str):
                errors.add("invalid_item")
                continue
            tool = item["type"]
            if tool == "error" and kind == "item.completed":
                item_errors += 1
            if tool not in _TOOLS:
                continue
            key = item.get("id", index)
            if not isinstance(key, (str, int)):
                errors.add("invalid_item")
                continue
            # Item IDs can restart on resume.
            key = (turns, key)
            if key in completed:
                errors.add("duplicate_tool")
                continue
            if key not in pending:
                tools[tool] += 1
            if kind == "item.started":
                pending[key] = list(_operations(item.get("command")))
                continue
            completed.add(key)
            requested = pending.pop(key, [])
            if tool == "command_execution":
                operations.update(requested or _operations(item.get("command")))
            if (item.get("status") in ("failed", "declined", "cancelled") or item.get("error")
                    or item.get("exit_code") not in (None, 0)):
                failures += 1

    if last_kind != "turn.completed":
        errors.add("incomplete_turn")
    if len(threads) > 1:
        if not allow_rotation or set(by_thread) != threads:
            errors.add("thread_mismatch")
        else:
            # The official no-progress policy can rotate session IDs. Count
            # only the last cumulative snapshot for each distinct thread.
            cli = {k: sum(t[k] for t in by_thread.values())
                   if all(t[k] is not None for t in by_thread.values()) else None
                   for k in _COUNTERS}
    usage = cli or dict.fromkeys(_COUNTERS)
    inputs, cached, outputs = (usage[k] for k in _COUNTERS[:3])
    if None in (inputs, cached, outputs):
        errors.add("missing_usage")
    uncached = inputs - cached if None not in (inputs, cached) else None
    usage_complete = not errors
    cost = None
    if usage_complete and rates:
        cost = (uncached * rates["input"] + cached * rates["cached_input"]
                + outputs * rates["output"]) / 1_000_000
    if pending:
        errors.add("incomplete_tool")
        for requested in pending.values():
            operations.update(requested)
    has_tool_data = turns > 0 or bool(tools)
    return dict(
        **usage, uncached_input_tokens=uncached,
        distinct_threads=len(threads), thread_totals=list(by_thread.values()),
        total_tokens=inputs + outputs if None not in (inputs, outputs) else None,
        uncached_plus_output=uncached + outputs if None not in (uncached, outputs) else None,
        usage_source="turn.completed" if cli else None, turns=turns,
        tool_calls=sum(tools.values()) if has_tool_data else None,
        tool_failures=failures if has_tool_data else None, tools=dict(tools),
        relcheck=dict(operations), incomplete_tools=len(pending),
        item_errors=item_errors, reconnects=reconnects, errors=sorted(errors), complete=not errors,
        usage_complete=usage_complete, estimated_usd=cost, rates_per_million=rates,
    )
