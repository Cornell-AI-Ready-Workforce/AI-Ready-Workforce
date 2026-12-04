"""L530 streamed workspace turns: progress deltas, the stored body contract, retries, deadline, fingerprint."""

from __future__ import annotations

import json
import asyncio
import logging
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import httpx2
import litellm
import pytest
from litellm import ServiceUnavailableError, Timeout

from app.core.config import get_settings
from app.db import llm_call_records
from app.providers.contracts import AssistantToolDefinition, QuickRetryPolicy
from app.providers.litellm_provider import LiteLLMProvider, _default_completion_fn, _extract_workspace_turn_wire
from app.providers.llm_call_context import LLMCallContext
from app.providers.model_catalog import SUPPORTED_MODEL_IDS
from app.providers.registry import invalidate_tenant_provider_cache
from app.providers.request_fingerprint import compute_request_fingerprint, normalize_request_params
from app.services.candidate_workspace_turn.thought_heading import latest_heading
from litellm_stream_helpers import Endless, FakeStream, Heartbeats, chunk, chunks_for, ended, record_pumps

# Captured before the fixture replaces litellm.completion with the outcome queue.
REAL_COMPLETION = litellm.completion
REAL_ACOMPLETION = litellm.acompletion
REAL_CHUNK_BUILDER = litellm.stream_chunk_builder
FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "litellm_streamed_workspace_turn.json").read_text())
EVENTS = [event for event in FIXTURE["sse"].split("\n\n") if event]
TOOLS = (
    AssistantToolDefinition(name="read", description="Read a file.", parameters={"type": "object"}),
    AssistantToolDefinition(name="write", description="Create a file.", parameters={"type": "object"}),
)
CONTEXT = LLMCallContext(tenant_id="tenant_a", purpose="candidate_workspace_assistant_turn", session_id="session-1",
                         assistant_turn_id="turn-1", step_index=0)


class HeadingSink:
    def __init__(self) -> None:
        self.deltas: list[str] = []

    def on_reasoning_delta(self, text: str) -> None:
        self.deltas.append(text)

    def heading(self) -> str | None:
        return latest_heading("".join(self.deltas))


def unavailable() -> ServiceUnavailableError:
    return ServiceUnavailableError(message="PRIVATE", model="test", llm_provider="openai")


@pytest.fixture
def streamed(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "https://litellm.local/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    monkeypatch.setattr(settings, "provider_request_timeout_seconds", 240.0)
    monkeypatch.setattr("app.providers.litellm_provider.time.sleep", lambda _seconds: None)
    recorded: dict = {}
    monkeypatch.setattr(llm_call_records, "record_llm_call", lambda **kwargs: recorded.update(kwargs))
    calls: list[dict] = []
    outcomes: list = []

    def completion(**kwargs):
        calls.append(kwargs)
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    async def async_completion(**kwargs):
        return completion(**kwargs)

    monkeypatch.setattr("litellm.completion", completion)
    monkeypatch.setattr("litellm.acompletion", async_completion)
    provider = LiteLLMProvider(agent_type="assistant", available_models=set(SUPPORTED_MODEL_IDS),
                               completion_fn=_default_completion_fn)
    return provider, recorded, calls, outcomes


def serve_sse(monkeypatch, events: list[str]) -> list[dict]:
    """Send litellm.completion through the real OpenAI SDK to a mock gateway that streams ``events``."""
    requests: list[dict] = []
    body = "".join(f"{event}\n\n" for event in events).encode()

    async def gateway(_transport, request):
        requests.append(json.loads(request.content))
        response = httpx2.Response if isinstance(request, httpx2.Request) else httpx.Response
        return response(200, headers=FIXTURE["headers"], content=body)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", gateway)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", gateway)
    monkeypatch.setattr("litellm.completion", REAL_COMPLETION)
    monkeypatch.setattr("litellm.acompletion", REAL_ACOMPLETION)
    return requests


def test_fixture_stream_keeps_the_stored_body_contract(streamed, monkeypatch):
    provider, recorded, _calls, _outcomes = streamed
    requests = serve_sse(monkeypatch, EVENTS)
    sink = HeadingSink()

    output = provider.workspace_turn("Write the museum index.", tools=TOOLS, context=CONTEXT, progress=sink)

    assert requests[0]["stream"] is True and requests[0]["stream_options"] == {"include_usage": True}
    body = json.loads(recorded["raw_response_body"])
    message = body["choices"][0]["message"]
    assert {"content", "reasoning_content", "thinking_blocks", "tool_calls"} <= set(message)
    assert message["thinking_blocks"] == [{"type": "thinking", "thinking": message["reasoning_content"]}]
    call = message["tool_calls"][0]
    assert "__thought__" in call["id"]
    assert call["provider_specific_fields"]["thought_signature"] == "c2lnbmF0dXJlLXBsYWNlaG9sZGVy"
    assert "".join(sink.deltas) == message["reasoning_content"] and len(sink.deltas) == 8
    assert body["usage"]["completion_tokens_details"]["reasoning_tokens"] > 0
    assert recorded["completion_tokens"] == body["usage"]["completion_tokens"]
    assert recorded["finish_reason"] == body["choices"][0]["finish_reason"] == "tool_calls"
    assert recorded["thought_heading"] == "Preparing Museum Index"
    # No gateway cost header arrives on a stream; the catalog prices the streamed usage.
    assert recorded["cost_source"] == "litellm_calculated" and recorded["cost_usd"] > 0
    headers = FIXTURE["headers"]
    assert recorded["gateway_call_id"] == headers["x-litellm-call-id"]
    assert recorded["upstream_model"] == headers["x-litellm-model-name"]
    # On a stream the gateway's duration header times only its wait for response headers.
    assert headers["x-litellm-response-duration-ms"] and recorded["gateway_duration_ms"] is None
    stored = json.loads(_extract_workspace_turn_wire(body, allowed_tool_names=frozenset({"read", "write"})))
    assert output.tool_name == stored["tool_name"] == "write"
    assert (output.arguments, output.tool_call_id) == (stored["arguments"], stored["tool_call_id"])


def test_stream_without_usage_records_null_tokens_unpriced(streamed, monkeypatch, caplog):
    provider, recorded, _calls, _outcomes = streamed
    serve_sse(monkeypatch, [event for event in EVENTS if '"usage"' not in event])
    caplog.set_level(logging.ERROR, logger="aiw.llm")

    provider.workspace_turn("Write the museum index.", tools=TOOLS, context=CONTEXT)

    # LiteLLM estimates usage when no chunk carries it; nothing estimated is stored or priced.
    assert (recorded["prompt_tokens"], recorded["completion_tokens"], recorded["total_tokens"]) == (None, None, None)
    assert (recorded["cost_usd"], recorded["cost_source"]) == (None, "unpriced")
    assert "usage" not in json.loads(recorded["raw_response_body"])
    [record] = [record for record in caplog.records if record.name == "aiw.llm" and record.levelno == logging.ERROR]
    payload = json.loads(record.getMessage())
    assert payload["event"] == "llm_stream_usage_missing" and payload["assistant_turn_id"] == "turn-1"
    assert payload["call_id"] and payload["trace_id"] and "Museum Index" not in record.getMessage()


def test_truncated_stream_fails_without_retry(streamed, monkeypatch, caplog):
    provider, recorded, _calls, _outcomes = streamed
    finish = next(index for index, event in enumerate(EVENTS) if '"finish_reason":"' in event)
    # Every delta, including the whole tool call, then the connection ends: no finish chunk, usage or [DONE].
    requests = serve_sse(monkeypatch, EVENTS[:finish])
    caplog.set_level(logging.INFO, logger="aiw.llm")

    # LiteLLM raises this for an OpenAI chat stream that ends with no finish reason.
    with pytest.raises(ServiceUnavailableError, match="Stream ended before a finish_reason was received"):
        provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT, retry_policy=QuickRetryPolicy())

    assert len(requests) == 1 and recorded == {}
    events = [json.loads(record.getMessage())["event"] for record in caplog.records if record.name == "aiw.llm"]
    assert "llm_call_failed" in events


def test_stream_that_ends_as_complete_with_no_finish_reason_fails(streamed):
    provider, recorded, calls, outcomes = streamed
    # A wrapper that LiteLLM does not fail: it ends without an error after the content delta.
    outcomes.append(FakeStream(chunks_for({"choices": [{"message": {"content": "Done."}}]})[:1]))

    with pytest.raises(RuntimeError, match="provider_litellm_stream_incomplete"):
        provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT, retry_policy=QuickRetryPolicy())

    assert len(calls) == 1 and recorded == {}


def test_stream_keys_leave_the_fingerprint_unchanged(streamed):
    provider, recorded, calls, outcomes = streamed
    outcomes.append(FakeStream(chunks_for({"choices": [{"message": {"content": "Done."}}]})))

    provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT)

    assert calls[0]["stream"] is True and calls[0]["stream_options"] == {"include_usage": True}
    wire = {key: value for key, value in calls[0].items() if key not in {"client", "acompletion"}}
    plain = {key: value for key, value in wire.items() if key not in {"stream", "stream_options"}}
    assert recorded["request_fingerprint"] == compute_request_fingerprint(plain)
    assert normalize_request_params(wire) == normalize_request_params(plain)
    assert "stream" not in recorded["request_params"] and recorded["thought_heading"] is None


def test_builder_cost_never_counts_as_provider_reported(streamed, monkeypatch):
    provider, recorded, _calls, outcomes = streamed
    chunks = chunks_for({"choices": [{"message": {"content": "Done."}}], "usage": {
        "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})
    chunks[0]._hidden_params = {"additional_headers": {"llm_provider-x-litellm-call-id": "gateway-call-1"}}
    outcomes.append(FakeStream(chunks))

    def builder_with_cost(chunk_list, messages=None):
        response = REAL_CHUNK_BUILDER(chunk_list, messages=messages)
        response._hidden_params["response_cost"] = 0.5  # what the builder stamps for a priced model
        return response

    monkeypatch.setattr("litellm.stream_chunk_builder", builder_with_cost)

    provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT)

    assert recorded["cost_source"] != "provider_reported" and recorded["gateway_call_id"] == "gateway-call-1"


def test_other_provider_calls_do_not_stream(streamed):
    provider, _recorded, calls, outcomes = streamed
    outcomes.append({"choices": [{"message": {"content": "A hint."}}]})

    provider.contextual_hint("Hint", context=CONTEXT)

    assert "stream" not in calls[0] and "stream_options" not in calls[0]


def done_stream() -> FakeStream:
    return FakeStream(chunks_for({"choices": [{"message": {"content": "Done."}}]}))


@pytest.mark.parametrize("policy", [None, QuickRetryPolicy()], ids=["provider_retries", "quick_retry"])
def test_failure_before_the_first_chunk_retries(streamed, policy):
    provider, recorded, calls, outcomes = streamed
    outcomes.extend([unavailable(), done_stream()])

    provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT, retry_policy=policy)

    assert len(calls) == 2 and outcomes == [] and recorded["finish_reason"] == "stop"


@pytest.mark.parametrize("policy", [None, QuickRetryPolicy()], ids=["provider_retries", "quick_retry"])
def test_failure_after_the_first_chunk_does_not_retry(streamed, policy):
    provider, recorded, calls, outcomes = streamed
    broken = FakeStream([chunk(reasoning_content="**Planning the Day**\n\n")], error=unavailable())
    outcomes.extend([broken, done_stream()])

    with pytest.raises(ServiceUnavailableError):
        provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT, retry_policy=policy)

    assert len(calls) == 1 and len(outcomes) == 1 and broken.closed and recorded == {}


def test_turn_retry_ends_35_seconds_before_the_stale_edge(client, candidate_headers, monkeypatch):
    from app.services import candidate_workspace_assistant_turn as turns
    from app.services.candidate_workspace_turn.lifecycle import _assistant_turn_stale_after
    from test_assistant_persona_v3 import _v3_session
    from workspace_turn_helpers import _post_message

    session_id = str(_v3_session().id)
    message_id = _post_message(client, candidate_headers, session_id, "Check the sources.")
    clock, ends = [0.0], []

    def completion(**kwargs):
        ends.append(clock[0] + kwargs["timeout"])
        if len(ends) > 1:
            return done_stream()
        clock[0] += 50.0  # fails before any chunk, inside the 60 s quick-retry limit
        raise unavailable()

    monkeypatch.setattr("litellm.completion", completion)
    async def async_completion(**kwargs):
        return completion(**kwargs)

    monkeypatch.setattr("litellm.acompletion", async_completion)
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", _default_completion_fn)
    monkeypatch.setattr("app.api.v1.endpoints.candidate_workspace.monotonic", lambda: clock[0])
    monkeypatch.setattr(turns, "monotonic", lambda: clock[0])
    monkeypatch.setattr("app.providers.litellm_provider.time.sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": message_id})

    assert response.status_code == 201, response.text
    # A re-posted turn can claim a resume at the stale edge; each attempt ends 35 s before it.
    assert ends == pytest.approx([_assistant_turn_stale_after().total_seconds() - 35.0] * 2)


DEADLINE = 0.4
# Wake-up slack after the attempt deadline; the stale window also includes executor and lifecycle slack.
MARGIN = 0.6


@pytest.fixture
def pumps(monkeypatch) -> list[threading.Thread]:
    return record_pumps(monkeypatch)


@pytest.fixture
def short_deadline(streamed, pumps):
    streamed[0]._request_timeout_seconds = DEADLINE  # below the provider's 5 s floor, for test speed only
    release = threading.Event()
    yield release
    release.set()
    ended(pumps)


def assert_deadline(provider: LiteLLMProvider, sink: HeadingSink | None = None) -> None:
    started = time.monotonic()
    with pytest.raises(Timeout, match="provider_litellm_stream_deadline"):
        provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT, progress=sink, retry_policy=QuickRetryPolicy())
    assert DEADLINE <= time.monotonic() - started < DEADLINE + MARGIN


def test_deadline_ends_silence_before_the_first_chunk(streamed, short_deadline, monkeypatch):
    provider, recorded, _calls, _outcomes = streamed
    calls = []

    async def silent(**kwargs):
        calls.append(kwargs)
        while not short_deadline.is_set():
            await asyncio.sleep(0.01)
        return FakeStream([])

    monkeypatch.setattr("litellm.acompletion", silent)

    assert_deadline(provider)

    assert len(calls) == 1 and recorded == {}
    assert calls[0]["timeout"] == float(calls[0]["headers"]["x-litellm-timeout"]) == DEADLINE


def test_deadline_ends_silence_after_a_chunk(streamed, short_deadline, pumps):
    provider, recorded, calls, outcomes = streamed
    stream = FakeStream([chunk(reasoning_content="**Planning the Day**\n\n")], block=short_deadline)
    outcomes.append(stream)
    sink = HeadingSink()

    assert_deadline(provider, sink)

    assert len(calls) == 1 and sink.deltas == ["**Planning the Day**\n\n"] and recorded == {}
    short_deadline.set()
    assert ended(pumps) and stream.closed


def test_deadline_stops_a_stream_that_keeps_sending(streamed, short_deadline, pumps):
    provider, recorded, calls, outcomes = streamed
    stream = Endless(short_deadline)
    outcomes.append(stream)

    assert_deadline(provider)

    assert ended(pumps) and len(calls) == 1 and stream.closed and recorded == {}


def test_sink_failure_stops_the_worker(streamed, short_deadline, pumps):
    provider, recorded, calls, outcomes = streamed
    stream = Endless(short_deadline)
    outcomes.append(stream)

    class Broken(HeadingSink):
        def on_reasoning_delta(self, text: str) -> None:
            raise RuntimeError("progress_sink_broken")

    with pytest.raises(RuntimeError, match="progress_sink_broken"):
        provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT, progress=Broken(), retry_policy=QuickRetryPolicy())

    assert ended(pumps) and len(calls) == 1 and stream.closed and recorded == {}


def test_late_caller_still_reads_a_finished_stream(streamed, short_deadline):
    provider, recorded, calls, outcomes = streamed
    outcomes.append(FakeStream(chunks_for({"choices": [{"message": {
        "content": "Done.", "reasoning_content": "**Planning the Day**\n\n"}}]})))

    class Slow(HeadingSink):
        def on_reasoning_delta(self, text: str) -> None:
            super().on_reasoning_delta(text)
            threading.Event().wait(DEADLINE + 0.2)  # a slow progress write; the worker ends meanwhile

    provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT, progress=Slow(), retry_policy=QuickRetryPolicy())

    assert len(calls) == 1 and recorded["finish_reason"] == "stop"
    assert recorded["thought_heading"] == "Planning the Day"


def test_deadline_holds_for_a_slow_caller_on_a_live_stream(streamed, short_deadline):
    provider, recorded, calls, outcomes = streamed
    outcomes.append(Endless(short_deadline))

    class Slow(HeadingSink):
        def on_reasoning_delta(self, text: str) -> None:
            super().on_reasoning_delta(text)
            if len(self.deltas) > 50:  # bounds a regression: the stream then ends without a finish reason
                short_deadline.set()
            threading.Event().wait(0.05)  # slower than the stream, so the queue never empties

    assert_deadline(provider, Slow())

    assert len(calls) == 1 and recorded == {}


def test_deadline_cuts_a_heartbeat_only_stream(streamed, monkeypatch, pumps):
    provider, recorded, _calls, _outcomes = streamed
    provider._request_timeout_seconds = DEADLINE
    server = ThreadingHTTPServer(("127.0.0.1", 0), Heartbeats)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    provider._base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    monkeypatch.setattr("litellm.completion", REAL_COMPLETION)
    monkeypatch.setattr("litellm.acompletion", REAL_ACOMPLETION)
    try:
        assert_deadline(provider)

        # Task cancellation ends the pending read despite successful heartbeat reads.
        assert ended(pumps) and recorded == {}
    finally:
        server.shutdown()
        server.server_close()



def test_empty_stream_fails_explicitly(streamed):
    provider, recorded, calls, outcomes = streamed
    outcomes.append(FakeStream([]))

    with pytest.raises(RuntimeError, match="provider_litellm_stream_empty"):
        provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT)

    assert len(calls) == 1 and recorded == {}
