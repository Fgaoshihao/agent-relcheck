"""Offline checks for meter and pilot replay. No external model or data downloads."""
import json

import pytest

from evaluation.long_chain import model, offline, series


def counts(inputs, cached, outputs, reasoning=0):
    return dict(zip(model.FIELDS, (inputs, cached, outputs, reasoning)))


def test_turn_meter_adds_compression_and_avoids_double_counting(tmp_path):
    session = tmp_path / "session.jsonl"
    def record(turn, idx, usage):
        return json.dumps(dict(type="token_usage_record", payload=dict(
            thread_id="A", turn_id=turn, response_id=idx, usage=usage))) + "\n"

    before = counts(110, 45, 8)
    cli = model.usage_delta(counts(170, 90, 13, 2), before)
    assert cli == counts(60, 45, 5, 2)
    session.write_text(record(1, 1, before) + record(2, 2, counts(30, 25, 7)) + record(2, 3, cli))
    measured, rows = model.response_usage(session, "A", 2, cli)
    assert measured == counts(90, 70, 12, 2)
    assert len(rows) == 2
    assert model._cost({"delta": measured}) == 32
    with pytest.raises(ValueError, match="Incomplete"):
        model.response_usage(session, "A", 3, cli)
    with pytest.raises(ValueError, match="Mismatched"):
        model.response_usage(session, "B", 2, cli)
    with pytest.raises(ValueError, match="Inconsistent"):
        model.usage_delta(counts(10, 50, 0), {})


def test_cached_failure_reported_once_for_feedback():
    failure = dict(status="fail", check="x", message="wrong", evidence={"judge_cache": "miss"})
    cached = dict(failure, evidence={"judge_cache": "hit"})
    assert series.feedback([failure, cached]) == [dict(rule="x", feedback="wrong")]
    assert series.feedback([cached]) == []


def test_archive_traffic_is_replayed_without_model():
    data = offline.audit()
    assert data["judge"]["requests"] == data["judge"]["unchanged_statuses"] == 14
    assert data["judge"]["provider_calls"] == 9
    assert data["judge"]["skipped_total"] == 59704
    assert len(data["actions"]["parsed_after_suffix_removal"]) == 12
    assert data["actions"]["rejected"] == [29, 30]
