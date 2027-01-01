"""Owned OTLP providers and the operational-data boundary for API and workers."""

from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime
from time import perf_counter
from urllib.parse import urlsplit

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import AlwaysOffExemplarFilter, Histogram, MeterProvider
from opentelemetry.sdk.metrics.export import AggregationTemporality, PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import SpanContext, SpanKind, Status, StatusCode, TraceState
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from sqlalchemy.pool import QueuePool

from app.core.config import Settings
from app.core.telemetry_request import count_query

_runtime: TelemetryRuntime | None = None
_ATTRIBUTES = {"http.route", "http.request.method", "http.response.status_code", "operation", "outcome", "job.type"}
_JOB_TYPES = {
    "generate", "score", "private_feedback", "annotate_segments", "redteam", "export",
    "evidence_packet", "quality_evaluate", "interpretation_generate", "candidate_debrief_summary",
    "fairness_smoke_run", "memory_reindex", "session_digest_refresh", "send_email", "feedback_chat_reply",
    "assessment_autorevoke", "research_export", "session_timebox_sweep",
}
_OPERATIONS = {"job.execute", "provider.call", "job.complete", "db.query", "db.pool.acquire", "db.transaction", "db.commit", "job.queue"}
_job_type: ContextVar[str | None] = ContextVar("telemetry_job_type", default=None)
_HEALTH_PATHS = {"/health", "/v1/meta/health", "/v1/meta/ready"}


def _without_trace_state(context: SpanContext | None) -> SpanContext | None:
    if context is None:
        return None
    return SpanContext(context.trace_id, context.span_id, context.is_remote, context.trace_flags, TraceState())


class OperationalSpanExporter(SpanExporter):
    """Filter before an exporter can serialize attributes, events, or exceptions."""

    def __init__(self, exporter: SpanExporter, resource: Resource):
        self.exporter = exporter
        self.resource = resource

    def export(self, spans):
        filtered = []
        for span in spans:
            attributes = {key: value for key, value in (span.attributes or {}).items() if key in _ATTRIBUTES}
            if span.kind == SpanKind.SERVER:
                name = f"{attributes.get('http.request.method', 'HTTP')} {attributes.get('http.route', '')}".strip()
            elif span.name in _OPERATIONS or span.name in {
                "fastapi.dependencies", "fastapi.endpoint", "fastapi.serialize", "fastapi.background_task",
            }:
                name = span.name
            else:
                name = "operation"
            filtered.append(ReadableSpan(
                name=name, context=_without_trace_state(span.context), parent=_without_trace_state(span.parent),
                resource=self.resource, attributes=attributes, kind=span.kind,
                status=Status(span.status.status_code), start_time=span.start_time, end_time=span.end_time,
                instrumentation_scope=span.instrumentation_scope,
            ))
        return self.exporter.export(filtered)

    def shutdown(self):
        self.exporter.shutdown()

    def force_flush(self, timeout_millis=30000):
        return self.exporter.force_flush(timeout_millis)


class TelemetryRuntime:
    def __init__(self, settings: Settings, *, service_name: str):
        self.enabled = settings.telemetry_enabled
        self.tracer_provider = None
        self.meter_provider = None
        self.fastapi_config = {
            "auto_configure": False, "logs": False, "operation_spans": False,
            "tracing": self.enabled, "metrics": self.enabled,
            "exclude": lambda scope: scope.get("path") in _HEALTH_PATHS,
        }
        if not self.enabled:
            return
        endpoint = settings.telemetry_otlp_endpoint.rstrip("/")
        parsed = urlsplit(endpoint)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment or parsed.path):
            raise ValueError("AIW_TELEMETRY_OTLP_ENDPOINT must be an HTTP(S) base URL without credentials, query, or path")
        # Resource.create() merges arbitrary OTEL_RESOURCE_ATTRIBUTES; this boundary must not.
        resource = Resource({
            "service.name": service_name,
            "service.version": settings.git_sha or settings.api_version,
            "deployment.environment.name": settings.runtime_env,
        })
        self.tracer_provider = TracerProvider(
            resource=resource, sampler=ParentBased(TraceIdRatioBased(settings.telemetry_sample_ratio)),
        )
        self.tracer_provider.add_span_processor(BatchSpanProcessor(
            OperationalSpanExporter(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces", headers={}, timeout=2), resource),
            max_queue_size=256, max_export_batch_size=128, schedule_delay_millis=1000, export_timeout_millis=2000,
        ))
        self.meter_provider = MeterProvider(
            resource=resource,
            exemplar_filter=AlwaysOffExemplarFilter(),
            metric_readers=[PeriodicExportingMetricReader(
                OTLPMetricExporter(
                    endpoint=f"{endpoint}/v1/metrics", headers={}, timeout=2,
                    # EMF forwards histogram statistic sets without subtracting prior exports.
                    preferred_temporality={Histogram: AggregationTemporality.DELTA},
                ),
                export_interval_millis=30000, export_timeout_millis=2000,
            )],
            views=[View(instrument_name="*", attribute_keys=_ATTRIBUTES)],
        )
        self.tracer = self.tracer_provider.get_tracer("aiw")
        self.duration = self.meter_provider.get_meter("aiw").create_histogram(
            "aiw.operation.duration", unit="s",
            explicit_bucket_boundaries_advisory=(
                0, .001, .005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 20, 30, 60, 120, 300, 600,
            ),
        )
        self.query_count = self.meter_provider.get_meter("aiw").create_histogram(
            "aiw.db.queries_per_request", unit="{query}",
            explicit_bucket_boundaries_advisory=(0, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000),
        )
        self.fastapi_config.update(tracer_provider=self.tracer_provider, meter_provider=self.meter_provider)

    def __enter__(self):
        global _runtime
        self.previous = _runtime
        _runtime = self
        return self

    def __exit__(self, *args):
        global _runtime
        _runtime = self.previous
        try:
            if self.meter_provider is not None:
                self.meter_provider.shutdown(timeout_millis=3000)
        finally:
            if self.tracer_provider is not None:
                self.tracer_provider.shutdown()

    @asynccontextmanager
    async def lifespan(self, app):
        with self:
            yield


def current_trace_parent() -> str | None:
    """Persist only W3C identifiers, never baggage or trace state."""
    if _runtime is None or not _runtime.enabled:
        return None
    context = trace.get_current_span().get_span_context()
    if not context.is_valid:
        return None
    return f"00-{context.trace_id:032x}-{context.span_id:016x}-{int(context.trace_flags):02x}"


def current_job_type() -> str | None:
    return _job_type.get()


@contextmanager
def operation(name: str, *, trace_parent: str | None = None, job_type: str | None = None):
    runtime = _runtime
    if runtime is None or not runtime.enabled:
        yield
        return
    if name not in _OPERATIONS:
        raise ValueError("Unknown operational span")
    attributes = {"operation": name}
    inherited_type = job_type if job_type is not None else _job_type.get()
    if inherited_type is not None:
        attributes["job.type"] = inherited_type if inherited_type in _JOB_TYPES else "other"
    parent = TraceContextTextMapPropagator().extract({"traceparent": trace_parent}) if trace_parent else None
    started = perf_counter()
    outcome = "ok"
    token = _job_type.set(inherited_type)
    try:
        with runtime.tracer.start_as_current_span(
            name, context=parent, attributes=attributes, record_exception=False, set_status_on_exception=False,
        ) as span:
            try:
                yield
            except BaseException:
                outcome = "error"
                span.set_status(StatusCode.ERROR)
                raise
            finally:
                span.set_attribute("outcome", outcome)
                runtime.duration.record(perf_counter() - started, {**attributes, "outcome": outcome})
    finally:
        _job_type.reset(token)


def record_queue_wait(*, ready_at: datetime, claimed_at: datetime, job_type: str, trace_parent: str | None):
    """Record eligible queue time after a successful claim; exclude retry backoff."""
    runtime = _runtime
    if runtime is None or not runtime.enabled:
        return
    duration = max(0.0, (claimed_at - ready_at).total_seconds())
    attributes = {
        "operation": "job.queue", "outcome": "ok",
        "job.type": job_type if job_type in _JOB_TYPES else "other",
    }
    runtime.duration.record(duration, attributes)
    parent = TraceContextTextMapPropagator().extract({"traceparent": trace_parent}) if trace_parent else None
    end = int(claimed_at.timestamp() * 1_000_000_000)
    span = runtime.tracer.start_span(
        "job.queue", context=parent, attributes=attributes, start_time=end - int(duration * 1_000_000_000),
    )
    span.end(end_time=end)


class TelemetryQueuePool(QueuePool):
    """Measure checkout, including queue wait, connection setup, and pre-ping."""

    def connect(self):
        with database_operation("db.pool.acquire"):
            return super().connect()


def instrument_database(engine):
    """Time driver execution without collecting SQL, parameters, or connection URLs."""
    from sqlalchemy import event
    from app.core.telemetry_database import instrument_transactions

    if not event.contains(engine, "before_cursor_execute", _query_started):
        event.listen(engine, "before_cursor_execute", _query_started)
        event.listen(engine, "after_cursor_execute", _query_finished)
        event.listen(engine, "handle_error", _query_failed)
        instrument_transactions(engine)


def _query_started(_connection, _cursor, _statement, _parameters, context, _executemany):
    if _runtime is not None and _runtime.enabled:
        count_query()
        context._aiw_transaction_timing = _connection.info.get("aiw_transaction_timing")
        context._aiw_query_operation = database_operation("db.query")
        context._aiw_query_operation.__enter__()


def database_operation(name):
    runtime = _runtime
    if runtime is None or not runtime.enabled:
        return nullcontext()
    span = trace.get_current_span()
    if span.get_span_context().is_valid and span.is_recording():
        return operation(name)
    return _database_duration(runtime, name)


@contextmanager
def _database_duration(runtime, name):
    # Preserve operation()'s metric attributes without opening a span or setting context tokens.
    attributes = {"operation": name}
    job_type = _job_type.get()
    if job_type is not None:
        attributes["job.type"] = job_type if job_type in _JOB_TYPES else "other"
    started = perf_counter()
    outcome = "ok"
    try:
        yield
    except BaseException:
        outcome = "error"
        raise
    finally:
        runtime.duration.record(perf_counter() - started, {**attributes, "outcome": outcome})


def _query_finished(_connection, _cursor, _statement, _parameters, context, _executemany):
    manager = getattr(context, "_aiw_query_operation", None)
    if manager is not None:
        context._aiw_query_operation = None
        manager.__exit__(None, None, None)


def _query_failed(error):
    context = error.execution_context
    transaction = getattr(context, "_aiw_transaction_timing", None)
    if transaction is not None:
        transaction.outcome = "error"
    manager = getattr(context, "_aiw_query_operation", None)
    if manager is not None:
        context._aiw_query_operation = None
        exc = error.original_exception
        manager.__exit__(type(exc), exc, exc.__traceback__)
