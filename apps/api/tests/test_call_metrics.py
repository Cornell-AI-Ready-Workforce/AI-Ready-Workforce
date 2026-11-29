"""Attempt-local stream times, provider usage and export exclusion for stored call metrics."""

import json
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db import llm_call_records
from app.models.model_calls import LLMCallRecordModel
from app.services.export_serialization import serialized_row
from app.services.research_exports import _llm_call_record, record_schemas
from app.services.retired_score_exports import RetiredScoreRows
from app.services.tenant_migration import _row_to_dict
from app.repositories.sql_store_domains.maps import SQLRowMap
from litellm_stream_helpers import FakeStream, chunk, chunks_for
from test_litellm_stream import CONTEXT, TOOLS, serve_sse, streamed as streamed

FIELDS = {"first_chunk_ms", "first_output_ms", "cached_tokens", "reasoning_tokens"}
EXCLUDED_FIELDS = FIELDS | {"stage"}
USAGE = {
    "prompt_tokens": 10,
    "completion_tokens": 5,
    "total_tokens": 15,
    "prompt_tokens_details": {"cached_tokens": 0},
    "completion_tokens_details": {"reasoning_tokens": 3},
}


@pytest.mark.parametrize("visible", ["text", "arguments", "none"])
def test_stream_times_observe_receipt_before_progress_and_preserve_body(streamed, monkeypatch, caplog, visible):
    from app.providers import litellm_stream
    import litellm
    from test_litellm_stream import unavailable

    provider, recorded, calls, outcomes = streamed
    clock = [10.0]
    monkeypatch.setattr("app.providers.litellm_provider.time.monotonic", lambda: clock[0])
    monkeypatch.setattr(litellm_stream, "monotonic", lambda: clock[0])
    caplog.set_level("INFO", logger="aiw.llm")
    completion = litellm.acompletion
    attempt_states = []

    async def fail_after_wait(**kwargs):
        from app.providers.litellm_provider import _current_completion_context

        attempt_states.append(_current_completion_context.get().stream_state)
        if not calls:
            clock[0] = 50.0
        return await completion(**kwargs)

    monkeypatch.setattr(litellm, "acompletion", fail_after_wait)
    finished = Event()
    delta = (
        {"content": "Done."}
        if visible == "text"
        else {
            "tool_calls": [
                {
                    "id": "call-1",
                    "index": 0,
                    "type": "function",
                    "function": {"name": "read", "arguments": '{"path":"file"}'},
                }
            ]
        }
        if visible == "arguments"
        else {}
    )
    tail = chunks_for({"choices": [{"message": delta}], "usage": USAGE})
    items = [chunk(role="assistant"), chunk(reasoning_content="private reasoning"), *tail]

    class TimedStream(FakeStream):
        async def __aiter__(self):
            for at, item in zip([50.125, 50.25, 50.75, 51, 51.25], self.chunks):
                clock[0] = at
                for choice in item.choices:
                    self.received_finish_reason = choice.finish_reason or self.received_finish_reason
                yield item
            finished.set()

    # Retry before the first chunk. Its elapsed time must not enter the stored response's times.
    outcomes.extend([unavailable(), TimedStream(items)])

    def slow_progress(_):
        assert finished.wait(2)
        clock[0] = 60.0

    sink = SimpleNamespace(on_reasoning_delta=slow_progress, heading=lambda: None)
    if visible == "none":
        with pytest.raises(RuntimeError):
            provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT, progress=sink)
    else:
        provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT, progress=sink)
    assert len(calls) == 2
    assert attempt_states[0] is not attempt_states[1]
    assert attempt_states[0].first_chunk_ms is None
    assert (recorded["first_chunk_ms"], recorded["first_output_ms"]) == (125, None if visible == "none" else 750)
    assert (recorded["cached_tokens"], recorded["reasoning_tokens"]) == (0, 3)
    assert FIELDS.isdisjoint(calls[-1])
    body = json.loads(recorded["raw_response_body"])
    assert FIELDS.isdisjoint(body) and body["usage"]["prompt_tokens_details"]["cached_tokens"] == 0
    if visible != "none":
        completed = next(
            json.loads(row.message) for row in caplog.records if '"event": "llm_call_completed"' in row.message
        )
        assert {key: completed[key] for key in FIELDS} == {key: recorded[key] for key in FIELDS}


@pytest.mark.parametrize(
    "usage",
    [
        USAGE,
        {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        {"prompt_tokens": 10, "completion_tokens": 5, "reasoning_tokens": 3},
    ],
)
def test_nonstream_usage_preserves_missing_versus_zero(streamed, usage):
    provider, recorded, _calls, outcomes = streamed
    outcomes.append({"choices": [{"message": {"content": "Done."}}], "usage": usage})
    provider.contextual_hint("Hi", context=CONTEXT)
    assert recorded["first_chunk_ms"] is recorded["first_output_ms"] is None
    assert recorded["cached_tokens"] == (0 if usage is USAGE else None)
    assert recorded["reasoning_tokens"] == (3 if usage is USAGE or "reasoning_tokens" in usage else None)


def test_real_nonstream_top_level_reasoning_zero_is_missing(streamed, monkeypatch):
    import httpx
    import httpx2

    from test_litellm_stream import REAL_COMPLETION

    provider, recorded, _calls, _outcomes = streamed
    requests = []
    body = {
        "id": "synthetic-completion",
        "object": "chat.completion",
        "created": 1,
        "model": "test",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "Done."},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "reasoning_tokens": 0},
    }

    def gateway(_transport, request):
        requests.append(json.loads(request.content))
        response = httpx2.Response if isinstance(request, httpx2.Request) else httpx.Response
        return response(200, headers={"content-type": "application/json"}, content=json.dumps(body).encode())

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", gateway)
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", gateway)
    monkeypatch.setattr("litellm.completion", REAL_COMPLETION)
    provider.contextual_hint("Hi", context=CONTEXT)
    assert len(requests) == 1 and not requests[0].get("stream", False)
    # LiteLLM Usage drops top-level reasoning_tokens=0 through its truthiness check.
    assert recorded["reasoning_tokens"] is None
    assert recorded["first_chunk_ms"] is recorded["first_output_ms"] is None


@pytest.mark.parametrize("stage", [None, "repair"])
def test_recorder_persists_metrics_but_research_rows_and_schemas_exclude_them(monkeypatch, stage):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    LLMCallRecordModel.__table__.create(engine)
    monkeypatch.setattr(llm_call_records, "get_session_for_tenant", lambda _: Session(engine))
    try:
        llm_call_records.record_llm_call(
            agent_type="assistant" if stage is None else "evaluator",
            provider="litellm",
            model_id_called="test",
            model_id_served="test",
            context=CONTEXT if stage is None else replace(CONTEXT, purpose="steps_judge"),
            request_fingerprint="fingerprint",
            request_params={},
            raw_response_body="{}",
            latency_ms=1000,
            first_chunk_ms=125,
            first_output_ms=750,
            cached_tokens=0,
            reasoning_tokens=3,
            stage=stage,
        )
        with Session(engine) as session:
            row = session.scalars(select(LLMCallRecordModel)).one()
            assert [
                getattr(row, name)
                for name in ("first_chunk_ms", "first_output_ms", "cached_tokens", "reasoning_tokens")
            ] == [125, 750, 0, 3]
            assert row.stage == stage
            assert EXCLUDED_FIELDS.isdisjoint(_llm_call_record(row))
            assert "stage" not in _llm_call_record(row)["request_params"]
            assert EXCLUDED_FIELDS.isdisjoint(serialized_row(row))
            assert EXCLUDED_FIELDS.isdisjoint(record_schemas("raw")["llm_calls"]["columns"])
            body, manifest = RetiredScoreRows([], [], []).table(LLMCallRecordModel, [row], frozenset())
            assert EXCLUDED_FIELDS.isdisjoint(json.loads(body))
            assert EXCLUDED_FIELDS.isdisjoint(manifest["columns"])
            internal = SQLRowMap(session_factory=lambda: Session(engine), model_cls=LLMCallRecordModel, key_attr="id")
            assert EXCLUDED_FIELDS <= internal._serialize_row(row).keys()
            assert EXCLUDED_FIELDS <= _row_to_dict(row).keys()
            retained = {name: getattr(row, name) for name in EXCLUDED_FIELDS}
            assert (
                llm_call_records.purge_raw_bodies_for_session(
                    session, tenant_id=CONTEXT.tenant_id, session_id=CONTEXT.session_id
                )
                == 1
            )
            session.flush()
            assert row.raw_response_body == ""
            assert {name: getattr(row, name) for name in EXCLUDED_FIELDS} == retained
    finally:
        engine.dispose()


def test_observer_reads_clock_only_for_first_events(monkeypatch):
    from app.providers import litellm_stream

    reads = []
    monkeypatch.setattr(litellm_stream, "monotonic", lambda: reads.append(1) or 1.0)
    state = litellm_stream.StreamState()
    state.observe(chunk(role="assistant"))
    for _ in range(10):
        state.observe(chunk(reasoning_content="reasoning"))
    state.observe(chunk(content="reply"))
    for _ in range(10):
        state.observe(chunk(content="more"))
    assert len(reads) == 2


@pytest.mark.parametrize(
    "reasoning,details,expected_reasoning,expected_cached",
    [
        pytest.param(False, {}, None, None, id="plain_unreported"),
        pytest.param(True, {}, None, None, id="reasoning_unreported"),
        pytest.param(
            True,
            {"completion_tokens_details": {"reasoning_tokens": 0}, "prompt_tokens_details": {"cached_tokens": 0}},
            0,
            0,
            id="reported_zero",
        ),
        pytest.param(
            True,
            {"completion_tokens_details": {"reasoning_tokens": 3}, "prompt_tokens_details": {"cached_tokens": 7}},
            3,
            7,
            id="reported_values",
        ),
        pytest.param(True, {"reasoning_tokens": 3}, 3, None, id="top_level_reasoning"),
        # LiteLLM Usage drops top-level reasoning_tokens=0 through its truthiness check.
        pytest.param(True, {"reasoning_tokens": 0}, None, None, id="top_level_zero"),
        pytest.param(False, {"prompt_tokens_details": {"cached_tokens": None}}, None, None, id="null_cached"),
    ],
)
def test_real_wrapper_preserves_reported_usage_and_existing_log_source(
    streamed, monkeypatch, caplog, reasoning, details, expected_reasoning, expected_cached
):
    import litellm
    from litellm.litellm_core_utils.streaming_handler import CustomStreamWrapper

    provider, recorded, _calls, _outcomes = streamed
    caplog.set_level("INFO", logger="aiw.llm")
    base = {"id": "synthetic-stream", "created": 1, "model": "test", "object": "chat.completion.chunk"}
    usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, **details}
    payloads = [{**base, "choices": [{"index": 0, "delta": {"role": "assistant"}}]}]
    if reasoning:
        payloads.append({**base, "choices": [{"index": 0, "delta": {"reasoning_content": "synthetic reasoning"}}]})
    payloads.extend(
        [
            {**base, "choices": [{"index": 0, "delta": {"content": "Done."}, "finish_reason": "stop"}]},
            {**base, "choices": [], "usage": usage},
        ]
    )
    requests = serve_sse(monkeypatch, ["data: " + json.dumps(row) for row in payloads] + ["data: [DONE]"])
    streams = []
    completion = litellm.acompletion

    async def capture(**kwargs):
        stream = await completion(**kwargs)
        streams.append(stream)
        return stream

    monkeypatch.setattr(litellm, "acompletion", capture)
    provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT)
    assert len(requests) == 1 and isinstance(streams[0], CustomStreamWrapper)
    assert recorded["reasoning_tokens"] == expected_reasoning
    assert recorded["cached_tokens"] == expected_cached
    assert recorded.get("stage") is None
    assert "stage" not in recorded["request_params"]
    completed = next(
        json.loads(row.message) for row in caplog.records if '"event": "llm_call_completed"' in row.message
    )
    if expected_reasoning is None:
        assert "reported_reasoning_tokens" not in completed
    else:
        assert completed["reported_reasoning_tokens"] == expected_reasoning
    body = json.loads(recorded["raw_response_body"])
    rebuilt_reasoning = body["usage"]["completion_tokens_details"]["reasoning_tokens"]
    assert completed["reasoning_tokens"] == rebuilt_reasoning
    if not details:
        # The wrapper estimates a count, but the new column must keep the provider's missing value.
        if reasoning:
            assert rebuilt_reasoning > 0
        else:
            assert rebuilt_reasoning == 0


def test_stream_interval_uses_one_clock_reference(streamed, monkeypatch):
    from app.providers import litellm_stream

    provider, recorded, _calls, outcomes = streamed
    clock = [0.0]
    monkeypatch.setattr("app.providers.litellm_provider.time.monotonic", lambda: clock[0])
    monkeypatch.setattr(litellm_stream, "monotonic", lambda: 4_000_000.0)

    class TimedStream(FakeStream):
        async def __aiter__(self):
            clock[0] = 0.25
            async for item in super().__aiter__():
                yield item

    outcomes.append(TimedStream(chunks_for({"choices": [{"message": {"content": "Done."}}]})))
    provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT)
    assert recorded["first_chunk_ms"] == recorded["first_output_ms"] == 250
