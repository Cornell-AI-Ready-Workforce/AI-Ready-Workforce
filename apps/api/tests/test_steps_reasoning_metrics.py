"""Top-level reasoning usage is observed without changing the pre-existing pricing input."""

import json

from app.services import steps_scoring
from test_steps_stream_support import CONTEXT, HEAD, Route, body, stream


def test_top_level_reasoning_is_stored_without_changing_cost_input(monkeypatch):
    usage = {"prompt_tokens": 12, "completion_tokens": 7, "reasoning_tokens": 3}
    transport = Route([(0, HEAD), (1, stream(usage=usage))]).transport()
    transport.send(body())
    observed, priced = [], []
    extract = steps_scoring._extract_llm_cost

    def cost(response, **kwargs):
        priced.append(response["usage"])
        return extract(response, **kwargs)

    monkeypatch.setattr(steps_scoring, "_extract_llm_cost", cost)
    monkeypatch.setattr(steps_scoring, "record_llm_call", lambda **kwargs: observed.append(kwargs))
    steps_scoring._record_calls(CONTEXT, transport, "high", [])
    assert observed[0]["reasoning_tokens"] == 3
    assert priced == [{"prompt_tokens": 12, "completion_tokens": 7}]


def test_top_level_observation_keeps_existing_exported_and_logged_values(monkeypatch, caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    usage = {"prompt_tokens": 12, "completion_tokens": 7, "reasoning_tokens": 3}
    transport = Route([(0, HEAD), (1, stream(usage=usage))]).transport()
    transport.send(body())
    observed = []
    monkeypatch.setattr(steps_scoring, "record_llm_call", lambda **kwargs: observed.append(kwargs))
    steps_scoring._record_calls(CONTEXT, transport, "high", [])
    call = next(json.loads(row.message) for row in caplog.records if '"event": "steps_judge_call"' in row.message)
    assert observed[0]["reasoning_tokens"] == 3
    assert observed[0]["request_params"]["reasoning_tokens"] is None
    assert call["reasoning_tokens"] is None
    assert call["reported_reasoning_tokens"] == 3
