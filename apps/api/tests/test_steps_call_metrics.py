"""Steps timings and usage survive accounting; every HTTP attempt has bounded telemetry."""

from types import SimpleNamespace
from dataclasses import replace
import json

import pytest
from aiw_scoring.engine_api import Response, TransportError
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core.config import get_settings
from app.core.telemetry import TelemetryRuntime, operation
from app.providers.llm_call_context import JobRuntimeExceeded
from app.services import steps_scoring
from test_steps_stream_support import CONTEXT, HEAD, Route, body, event, stream


@pytest.mark.parametrize(
    "schema,purpose,stage",
    [
        ("delegation_steps", "steps_judge", "initial"),
        ("delegation_steps", "steps_judge", "repair"),
        ("delegation_steps", "steps_judge", "fresh"),
        ("feedback_assistant_cards", "steps_cards", "initial"),
        ("feedback_assistant_cards", "steps_cards", "rewrite"),
        ("delegation_steps", "steps_judge", None),
    ],
)
def test_steps_records_first_chunk_first_output_usage_and_engine_stage(monkeypatch, schema, purpose, stage):
    usage = {
        "prompt_tokens": 12,
        "completion_tokens": 7,
        "prompt_tokens_details": {"cached_tokens": 2},
        "completion_tokens_details": {"reasoning_tokens": 3},
    }
    route = Route(
        [
            (0.1, HEAD),
            (0.2, event({"role": "assistant"})),
            (0.3, event({"reasoning_content": "private"})),
            (0.4, event({"content": "{}"})),
            (0, event({}, "stop")),
            (0, event(usage=usage)),
            (0, b"data: [DONE]\n\n"),
        ]
    )
    transport = route.transport()
    transport.send(body(schema))
    (record,) = transport.records()
    assert (record.first_chunk_ms, record.first_output_ms, record.cached_tokens, record.reasoning_tokens) == (
        300,
        1000,
        2,
        3,
    )
    recorded = []
    monkeypatch.setattr(steps_scoring, "record_llm_call", lambda **kwargs: recorded.append(kwargs))
    steps_scoring._record_calls(
        replace(CONTEXT, purpose=purpose),
        transport,
        "high",
        [{"nonce": "synthetic-nonce" if stage is not None else "unmatched", "dimension": "delegation", "stage": stage}],
    )
    (row,) = recorded
    assert (row["first_chunk_ms"], row["first_output_ms"], row["cached_tokens"], row["reasoning_tokens"]) == (
        300,
        1000,
        2,
        3,
    )
    assert row["stage"] == stage and row["raw_response_body"] == ""
    assert row["request_params"].keys() == {
        "route",
        "reasoning_effort",
        "timeout_seconds",
        "http_status",
        "reasoning_tokens",
    }


def test_steps_call_log_keeps_existing_first_content_timing_without_duplicate(caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    transport = Route(
        [
            (0.1, HEAD),
            (0.9, event({"content": "{}"})),
            (0, event({}, "stop")),
            (0, event(usage={})),
            (0, b"data: [DONE]\n\n"),
        ]
    ).transport()
    transport.send(body())
    (record,) = transport.records()
    assert record.first_output_ms == 1000
    logged = next(json.loads(row.message) for row in caplog.records if '"event": "steps_judge_call"' in row.message)
    assert "first_output_ms" not in logged
    assert logged["first_content_ms"] == 1000.0
    assert isinstance(logged["first_content_ms"], float)


@pytest.mark.parametrize("outcome", ["ok", "http_error", "timeout", "card_resends"])
def test_steps_provider_span_and_metric_cover_all_results(monkeypatch, outcome):
    reader, exporter = InMemoryMetricReader(), InMemorySpanExporter()
    monkeypatch.setattr("app.core.telemetry.OTLPSpanExporter", lambda **_: exporter)
    monkeypatch.setattr("app.core.telemetry.PeriodicExportingMetricReader", lambda *_, **__: reader)
    settings = get_settings().model_copy(update={"telemetry_enabled": True, "telemetry_sample_ratio": 1.0})
    pieces = (
        [(0, b"HTTP/1.1 503 X\r\nContent-Length: 0\r\n\r\n")]
        if outcome == "http_error"
        else [
            (0, HEAD),
            (0, event({"content": "{}"})),
            (0, event({}, "stop")),
            (0, event(usage={})),
            (0, b"data: [DONE]\n\n"),
        ]
    )
    resend = outcome == "card_resends"
    route = Route([(31, HEAD)], [(121, HEAD)], pieces) if resend else Route(pieces)
    transport = route.transport()
    if outcome == "timeout":
        monkeypatch.setattr(
            transport, "_post", lambda *args: (SimpleNamespace(), TransportError("TimeoutError", timeout=True))
        )
    with TelemetryRuntime(settings, service_name="aiw-worker") as runtime:
        schema = "feedback_assistant_cards"
        transport.send(body(schema, "medium") if resend else body())
        runtime.tracer_provider.force_flush()
        points = [
            point
            for resource in reader.get_metrics_data().resource_metrics
            for scope in resource.scope_metrics
            for metric in scope.metrics
            if metric.name == "aiw.operation.duration"
            for point in metric.data.data_points
        ]
    outcomes = ["error", "error", "ok"] if resend else ["ok" if outcome == "ok" else "error"]
    spans = exporter.get_finished_spans()
    assert len(spans) == len(outcomes)
    for span, result in zip(spans, outcomes):
        expected = {"operation": "provider.call", "job.type": "score", "outcome": result}
        assert span.name == "provider.call" and dict(span.attributes) == expected
        assert not span.events and not span.status.description
    assert {point.attributes["outcome"]: point.count for point in points} == {
        result: outcomes.count(result) for result in outcomes
    }
    for point in points:
        assert dict(point.attributes) == {"operation": "provider.call", "job.type": "score",
                                          "outcome": point.attributes["outcome"]}


def test_card_resend_records_keep_all_model_named_attempts_and_stage(monkeypatch):
    schema, dimension, stage = "feedback_assistant_cards", "delegation", "rewrite"
    stalled = [(0, HEAD), (0, event({'reasoning_content': 'synthetic-private-reasoning'})), (61, b'')]
    transport = Route(stalled, stalled, [(0, HEAD), (1, stream())]).transport()
    assert isinstance(transport.send(body(schema, 'medium')), Response)
    assert [r.resend for r in transport.records()] == [0, 1, 2]
    stored = []
    monkeypatch.setattr(steps_scoring, 'record_llm_call', lambda **kwargs: stored.append(kwargs))
    steps_scoring._record_calls(replace(CONTEXT, purpose='steps_cards'), transport, 'medium',
        [{'nonce': 'synthetic-nonce', 'dimension': dimension, 'stage': stage}])
    assert len(stored) == len({row['gateway_call_id'] for row in stored}) == 3
    assert [row['prompt_tokens'] for row in stored] == [None, None, 12]
    assert [row['completion_tokens'] for row in stored] == [None, None, 7]
    assert [row['stage'] for row in stored] == [stage] * 3
    assert [row['context'].dimension for row in stored] == [dimension] * 3
    assert [row['request_fingerprint'] for row in stored] == ['synthetic-nonce'] * 3
    assert [row['raw_response_body'] for row in stored] == [''] * 3
    assert [row['cost_source'] for row in stored[:2]] == ['unpriced'] * 2


def test_card_deadline_keeps_partial_usage_unpriced_without_engine_verdict(monkeypatch, caplog):
    route = Route([(0, HEAD), (1, event({'reasoning_content': 'private-fragment'})), (10, stream())])
    transport = route.transport(deadline=8)
    with pytest.raises(JobRuntimeExceeded):
        transport.send(body('feedback_assistant_cards', 'medium'))
    (attempt,) = transport.records()
    assert (attempt.dimension, attempt.first_chunk_ms, attempt.first_output_ms) == (None, 1000, None)
    assert attempt.transport_error == 'job_runtime_exceeded' and route.sockets[0].closed
    stored = []
    monkeypatch.setattr(steps_scoring, 'record_llm_call', lambda **kwargs: stored.append(kwargs))
    # The deadline interrupts send before the engine can record a row for this nonce.
    steps_scoring._record_calls(replace(CONTEXT, purpose='steps_cards'), transport, 'medium', [])
    (row,) = stored
    assert (row['context'].purpose, row['context'].dimension, row['stage']) == ('steps_cards', None, None)
    assert row['cost_source'] == 'unpriced' and row['total_tokens'] is None
    assert 'private-fragment' not in caplog.text + repr(stored)


def test_private_writer_captures_job_type_before_sending_on_engine_thread(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    reader, exporter = InMemoryMetricReader(), InMemorySpanExporter()
    monkeypatch.setattr("app.core.telemetry.OTLPSpanExporter", lambda **_: exporter)
    monkeypatch.setattr("app.core.telemetry.PeriodicExportingMetricReader", lambda *_, **__: reader)
    settings = get_settings().model_copy(update={"telemetry_enabled": True, "telemetry_sample_ratio": 1.0})
    with TelemetryRuntime(settings, service_name="aiw-worker") as runtime:
        with operation("job.execute", job_type="private_feedback"), ThreadPoolExecutor(1) as pool:
            transport = Route([(0, HEAD), (1, stream())]).transport()
            pool.submit(transport.send, body("feedback_assistant_cards", "medium")).result()
        runtime.tracer_provider.force_flush()
    provider, = [span for span in exporter.get_finished_spans() if span.name == "provider.call"]
    assert provider.attributes["job.type"] == "private_feedback"
