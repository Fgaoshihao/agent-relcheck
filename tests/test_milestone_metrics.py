"""Offline checks of stdout accounting. No solver or external test data needed."""
import json
import unittest

from evaluation.swe_milestone.metrics import summarize


RATES = {"input": 2, "cached_input": 0.5, "output": 8}


def turn(**updates):
    usage = dict(input_tokens=1000, cached_input_tokens=800, output_tokens=60,
                 reasoning_output_tokens=35)
    return {"type": "turn.completed", "usage": {**usage, **updates}}


def item(number, kind="command_execution", event="item.completed", **kwargs):
    return {"type": event, "item": dict(id=f"item_{number}", type=kind, **kwargs)}


class MilestoneMetricsTest(unittest.TestCase):
    def test_reconnect_needs_a_completed_turn_before_counting_usage(self):
        event = {"type": "error", "message": "Reconnecting... waiting for network"}
        self.assertFalse(summarize([turn(), event])["usage_complete"])
        result = summarize([event, event, turn()])
        self.assertEqual(result["reconnects"], 2)
        self.assertTrue(result["usage_complete"])
        self.assertEqual(result["total_tokens"], 1060)
        self.assertFalse(summarize([event, {"type": "turn.failed"}, turn()])["usage_complete"])

    def test_resume_counts_final_totals_once_and_all_tools(self):
        session = [{"type": "thread.started", "thread_id": "secret-thread"},
                   {"type": "turn.started"}]
        command = "/bin/zsh -lc 'cd /tmp && python3.11 -m relcheck -C . link a b; relcheck check'"
        events = [
            *session, item(0, event="item.started", command=command),
            item(0, command=command, exit_code=1, aggregated_output="secret-result"),
            item(1, "reasoning", text="secret-thought"), turn(),
            *session, item(0, command="env KEY=secret-key relcheck list\nrelcheck update abc"),
            item(1, "file_change", status="completed"), item(2, "mcp_tool_call", status="failed"),
            item(3, "agent_message", text="secret-message"),
            turn(input_tokens=1100, cached_input_tokens=890, output_tokens=70, reasoning_output_tokens=42),
        ]
        result = summarize(iter(events), rates=RATES)
        self.assertTrue(result["complete"])
        self.assertEqual(result["turns"], 2)
        self.assertEqual(result["input_tokens"], 1100)
        self.assertEqual(result["uncached_input_tokens"], 210)
        self.assertEqual(result["reasoning_output_tokens"], 42)
        self.assertEqual(result["total_tokens"], 1170)
        self.assertEqual(result["uncached_plus_output"], 280)
        self.assertAlmostEqual(result["estimated_usd"], .001425)
        self.assertEqual(result["tool_calls"], 4)
        self.assertEqual(result["tool_failures"], 2)
        self.assertEqual(result["tools"], {"command_execution": 2, "file_change": 1, "mcp_tool_call": 1})
        self.assertEqual(result["relcheck"], {"link": 1, "check": 1, "list": 1, "update": 1})
        self.assertNotIn("secret", json.dumps(result))

    def test_count_explicit_commands_only_and_no_default_prices(self):
        events = [
            item(0, command="echo 'relcheck delete this'; grep relcheck verify"),
            item(1, command="relcheck create a b c && /opt/bin/relcheck verify --brief"),
            item(2, command="relcheck check; relcheck relink x; relcheck unlink y; relcheck delete z"),
            item(3, "function_call_output", name="relcheck"), turn(),
        ]
        result = summarize(events)
        self.assertEqual(result["relcheck"],
                         dict(create=1, verify=1, check=1, relink=1, unlink=1, delete=1))
        self.assertIsNone(result["estimated_usd"])

    def test_unknown_counts_are_not_zero_or_charged(self):
        self.assertIsNone(summarize([])["tool_calls"])
        for events in ([], [turn(cached_input_tokens=None)], [turn(cached_input_tokens=1001)],
                       [turn(output_tokens=True)], [turn(), turn(input_tokens=999)],
                       [turn(), {"type": "turn.started"}], [{"type": "error", "message": "secret"}],
                       [turn(), {"type": "thread.started", "thread_id": "A"}],
                       [turn(), {"type": "turn.failed"}], [{"type": "turn.completed"}]):
            with self.subTest(events=events):
                result = summarize(events, rates=RATES)
                self.assertFalse(result["complete"])
                self.assertFalse(result["usage_complete"])
                self.assertTrue(result["errors"])
                self.assertIsNone(result["estimated_usd"])
                self.assertNotIn("secret", json.dumps(result))
        partial = summarize([turn(cached_input_tokens=None)])
        self.assertIsNone(partial["uncached_input_tokens"])
        self.assertEqual(partial["total_tokens"], 1060)

    def test_unfinished_actions_and_mixed_threads(self):
        result = summarize([item(1, event="item.started", command="relcheck check")])
        self.assertEqual(result["incomplete_tools"], 1)
        self.assertFalse(result["complete"])
        self.assertEqual(result["relcheck"], {"check": 1})
        threads = [{"type": "thread.started", "thread_id": i} for i in ("A", "B")]
        result = summarize([threads[0], turn(), threads[1], turn()], rates=RATES)
        self.assertIn("thread_mismatch", result["errors"])
        self.assertIsNone(result["estimated_usd"])

    def test_validate_rates(self):
        for rates in ({}, {**RATES, "input": -1}, {**RATES, "output": float("nan")},
                      {**RATES, "cached_input": True}):
            with self.assertRaises(ValueError):
                summarize([turn()], rates=rates)
