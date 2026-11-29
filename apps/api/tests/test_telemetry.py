from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import uuid4
from datetime import UTC, datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from runpy import run_path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry import trace
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeout

from app.core.config import get_settings
from app.core.telemetry import TelemetryRuntime, operation
from app.core.telemetry_request import DatabaseRequestMetricsMiddleware
from app.db.session import SessionLocal, database_engine_kwargs
from app.models.jobs import JobRunModel
from app.services.jobs import _claim_next_job, _execute_job_with_principal


@pytest.fixture
def collector(request):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(getattr(request, "param", 200))
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_api_and_durable_worker_export_only_operational_data(collector, monkeypatch):
    endpoint, requests = collector
    secret = "private-person@example.test"
    # Resource.create() would silently merge these deployment-supplied attributes.
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", f"candidate.email={secret}")
    settings = get_settings().model_copy(update={
        "telemetry_enabled": True,
        "telemetry_otlp_endpoint": endpoint,
        "telemetry_sample_ratio": 1.0,
    })
    runtime = TelemetryRuntime(settings, service_name="aiw-api")
    app = FastAPI(telemetry=runtime.fastapi_config, lifespan=runtime.lifespan)
    app.add_middleware(DatabaseRequestMetricsMiddleware, runtime=runtime)
    jobs = []

    @app.post("/sessions/{candidate}")
    def submit(candidate: str, body: dict):
        with SessionLocal() as db:
            row = JobRunModel(
                id=str(uuid4()), tenant_id="tenant_a", created_by="staff",
                job_type="score", target_type="probe", target_id="probe",
                status="pending", request_payload={"content": body},
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            db.expunge(row)
            jobs.append(row)
        return {"accepted": True}

    @app.get("/invalid/{value}")
    def invalid(value: int):
        return value

    @app.get("/health")
    def health():
        return {"ok": True}

    def failed_provider(job):
        with SessionLocal() as db:
            assert db.scalar(text("SELECT :private_value"), {"private_value": secret}) == secret
        with SessionLocal() as db, pytest.raises(DBAPIError):
            db.execute(text("SELECT CAST(:private_value AS integer)"), {"private_value": secret})
        def provider():
            with operation("provider.call"):
                trace.get_current_span().add_event("private", {"content": secret})
                raise RuntimeError(secret)

        # Scoring fans out provider calls using copied contexts.
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(copy_context().run, provider).result()

    with TestClient(app) as client:
        assert client.post(f"/sessions/{secret}?unrecognized_key={secret}", json={"text": secret}).status_code == 200
        assert client.get(f"/invalid/{secret}").status_code == 422
        assert client.get("/health").status_code == 200
        with TelemetryRuntime(settings, service_name="aiw-worker"):
            with pytest.raises(RuntimeError, match=secret):
                _execute_job_with_principal(jobs[0], executor=failed_provider)
            from app.db.router import _build_engine
            isolated = _build_engine(settings.database_url)
            try:
                with isolated.connect() as connection:
                    assert connection.scalar(text("SELECT 1")) == 1
                    with operation("job.complete", job_type="assessment_autorevoke"):
                        assert connection.scalar(text("SELECT 2")) == 2
            finally:
                isolated.dispose()
        assert not trace.get_current_span().get_span_context().is_valid

    assert requests
    qa_exports = run_path(str(Path(__file__).parents[3] / "apps/app/tests/support/otlp_collector.py"))["Exports"]()
    for path, body in requests:
        qa_exports.receive(path, body)
    assert not qa_exports.violations
    assert all(secret.encode() not in body for _, body in requests)
    assert all(path in {"/v1/traces", "/v1/metrics"} for path, _ in requests)
    spans = [
        span
        for path, body in requests if path == "/v1/traces"
        for resource in ExportTraceServiceRequest.FromString(body).resource_spans
        for scope in resource.scope_spans for span in scope.spans
    ]
    worker = next(span for span in spans if span.name == "job.execute")
    provider = next(span for span in spans if span.name == "provider.call")
    _, trace_id, parent_id, _ = jobs[0].trace_parent.split("-")
    assert worker.trace_id.hex() == trace_id
    assert worker.parent_span_id.hex() == parent_id
    assert provider.parent_span_id == worker.span_id
    database = [span for span in spans if span.name == "db.query" and span.parent_span_id == worker.span_id]
    assert len(database) >= 2
    assert any(span.status.code == 2 for span in database)
    completion = next(span for span in spans if span.name == "job.complete")
    assert any(attr.key == "job.type" and attr.value.string_value == "assessment_autorevoke" for attr in completion.attributes)
    assert any(span.name == "db.query" and span.parent_span_id == completion.span_id for span in spans)
    assert any(
        span.name == "db.query" and not any(attr.key == "job.type" for attr in span.attributes)
        for span in spans
    )
    for span in [worker, provider, *database]:
        assert any(attr.key == "job.type" and attr.value.string_value == "score" for attr in span.attributes)
    assert worker.status.code == 2
    assert not any(span.events or span.links or span.trace_state or span.status.message for span in spans)
    assert not any("health" in span.name for span in spans)
    metrics = [
        metric
        for path, body in requests if path == "/v1/metrics"
        for resource in ExportMetricsServiceRequest.FromString(body).resource_metrics
        for scope in resource.scope_metrics for metric in scope.metrics
    ]
    duration = next(metric for metric in metrics if metric.name == "http.server.request.duration")
    assert sum(point.count for point in duration.histogram.data_points) == 2
    queries = next(metric for metric in metrics if metric.name == "aiw.db.queries_per_request")
    assert queries.unit == "{query}" and queries.histogram.aggregation_temporality == 1
    assert sorted((p.count, p.sum) for p in queries.histogram.data_points) == [(1, 0), (1, 2)]
    operations = next(metric for metric in metrics if metric.name == "aiw.operation.duration")
    assert all(point.explicit_bounds[-1] == 600 for point in operations.histogram.data_points)
    scoring_operations = {
        next(attr.value.string_value for attr in point.attributes if attr.key == "operation")
        for point in operations.histogram.data_points
        if any(attr.key == "job.type" and attr.value.string_value == "score" for attr in point.attributes)
    }
    assert {"job.execute", "provider.call", "db.query", "db.pool.acquire"} <= scoring_operations


@pytest.mark.parametrize("parent_kind,failed", [
    ("none", False), ("nonrecording", False), ("unsampled", True),
    ("recording", False), ("recording", True),
])
def test_database_queries_only_trace_recording_parents(monkeypatch, parent_kind, failed):
    exporter = InMemorySpanExporter()
    reader = InMemoryMetricReader()
    monkeypatch.setattr("app.core.telemetry.OTLPSpanExporter", lambda **kwargs: exporter)
    monkeypatch.setattr("app.core.telemetry.PeriodicExportingMetricReader", lambda *args, **kwargs: reader)
    settings = get_settings().model_copy(update={
        "telemetry_enabled": True,
        "telemetry_otlp_endpoint": "http://127.0.0.1:4318",
        "telemetry_sample_ratio": 0.0 if parent_kind == "unsampled" else 1.0,
    })
    ambient = trace.get_current_span()
    with TelemetryRuntime(settings, service_name="aiw-worker"):
        if parent_kind in {"recording", "unsampled"}:
            parent = operation("job.execute", job_type="score")
        elif parent_kind == "nonrecording":
            parent = trace.use_span(trace.NonRecordingSpan(trace.SpanContext(
                trace_id=1, span_id=2, is_remote=True, trace_flags=trace.TraceFlags(1),
            )))
        else:
            parent = trace.use_span(trace.INVALID_SPAN)
        with parent:
            current = trace.get_current_span()
            with SessionLocal() as db:
                if failed:
                    with pytest.raises(DBAPIError):
                        db.execute(text("SELECT 1 / 0"))
                else:
                    assert db.scalar(text("SELECT 1")) == 1
            assert trace.get_current_span() is current
        assert trace.get_current_span() is ambient
        points = [
            point
            for resource in reader.get_metrics_data().resource_metrics
            for scope in resource.scope_metrics for metric in scope.metrics
            if metric.name == "aiw.operation.duration"
            for point in metric.data.data_points
            if point.attributes["operation"] == "db.query"
        ]
    spans = exporter.get_finished_spans()
    if parent_kind == "recording":
        assert {span.name for span in spans} == {"job.execute", "db.query", "db.pool.acquire", "db.transaction"}
        job = next(span for span in spans if span.name == "job.execute")
        query = next(span for span in spans if span.name == "db.query")
        assert query.parent.span_id == job.context.span_id
        assert query.context.trace_id == job.context.trace_id
        assert query.status.status_code == (trace.StatusCode.ERROR if failed else trace.StatusCode.UNSET)
    else:
        assert spans == ()
    assert len(points) == 1
    assert points[0].count == 1
    assert points[0].sum > 0
    assert dict(points[0].attributes) == {
        "operation": "db.query", "outcome": "error" if failed else "ok",
        **({"job.type": "score"} if parent_kind in {"recording", "unsampled"} else {}),
    }


@pytest.mark.parametrize(("status", "rescheduled"), [
    ("pending", False), ("pending", True), ("retrying", True), ("running", False),
])
def test_queue_duration_counts_only_eligible_wait_once_per_successful_claim(collector, status, rescheduled, client):
    from app.core.principal_context import PrincipalContext, with_principal

    endpoint, requests = collector
    settings = get_settings().model_copy(update={
        "telemetry_enabled": True, "telemetry_otlp_endpoint": endpoint, "telemetry_sample_ratio": 1.0,
    })
    now = datetime.now(UTC)
    ready = now - timedelta(seconds=10)
    with SessionLocal() as db:
        db.add(JobRunModel(
            id=str(uuid4()), tenant_id="tenant_a", created_by="staff", job_type="score",
            target_type="probe", target_id="probe", status=status, request_payload={},
            created_at=ready if status == "pending" and not rescheduled else now - timedelta(hours=1),
            next_attempt_at=ready if rescheduled else None,
            lease_owner="expired-worker" if status == "running" else None,
            lease_expires_at=ready if status == "running" else None,
        ))
        db.commit()
    with TelemetryRuntime(settings, service_name="aiw-worker"), with_principal(
        PrincipalContext(tenant_id="tenant_a", user_id="worker", actor_type="worker", roles=("worker",))
    ):
        assert _claim_next_job(worker_id="probe", now=now) is not None
        assert _claim_next_job(worker_id="probe", now=now) is None
    points = [
        point
        for path, body in requests if path == "/v1/metrics"
        for resource in ExportMetricsServiceRequest.FromString(body).resource_metrics
        for scope in resource.scope_metrics for metric in scope.metrics
        if metric.name == "aiw.operation.duration"
        for point in metric.histogram.data_points
        if any(attr.key == "operation" and attr.value.string_value == "job.queue" for attr in point.attributes)
    ]
    assert len(points) == 1
    assert points[0].count == 1
    assert points[0].sum == pytest.approx(10)


def test_disabled_telemetry_ignores_ambient_export_configuration(collector, monkeypatch):
    endpoint, requests = collector
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", endpoint)
    runtime = TelemetryRuntime(get_settings(), service_name="aiw-api")
    app = FastAPI(telemetry=runtime.fastapi_config, lifespan=runtime.lifespan)
    app.add_middleware(DatabaseRequestMetricsMiddleware, runtime=runtime)

    @app.get("/probe")
    def probe():
        with SessionLocal() as db:
            assert db.scalar(text("SELECT 1")) == 1
            db.commit()
        with operation("provider.call"):
            return {"ok": True}

    with TestClient(app) as client:
        assert client.get("/probe").json() == {"ok": True}
    assert requests == []


@pytest.mark.parametrize("endpoint", ["", "ftp://collector", "http://user:password@collector", "https://collector?token=secret"])
def test_enabled_telemetry_rejects_invalid_export_configuration(endpoint):
    settings = get_settings().model_copy(update={"telemetry_enabled": True, "telemetry_otlp_endpoint": endpoint})
    with pytest.raises(ValueError, match="AIW_TELEMETRY_OTLP_ENDPOINT"):
        TelemetryRuntime(settings, service_name="aiw-api")


@pytest.mark.parametrize("collector", [503], indirect=True)
def test_exporter_failure_does_not_fail_requests_or_keep_providers_active(collector):
    endpoint, requests = collector
    settings = get_settings().model_copy(update={
        "telemetry_enabled": True, "telemetry_otlp_endpoint": endpoint, "telemetry_sample_ratio": 1.0,
    })
    for _ in range(2):
        runtime = TelemetryRuntime(settings, service_name="aiw-api")
        app = FastAPI(telemetry=runtime.fastapi_config, lifespan=runtime.lifespan)

        @app.get("/probe")
        def probe():
            with operation("provider.call"):
                return {"ok": True}

        with TestClient(app) as client:
            assert client.get("/probe").json() == {"ok": True}
        from app.core.telemetry import current_trace_parent
        with operation("provider.call"):
            assert current_trace_parent() is None
    assert requests


@pytest.mark.parametrize("enabled", [True, False])
def test_pool_acquisition_records_contention_and_recovers_without_changing_checkout(collector, enabled):
    endpoint, requests = collector
    settings = get_settings().model_copy(update={
        "telemetry_enabled": enabled, "telemetry_otlp_endpoint": endpoint, "telemetry_sample_ratio": 1.0,
    })
    kwargs = database_engine_kwargs(settings.database_url, settings=settings)
    kwargs.update(pool_size=1, max_overflow=0, pool_timeout=0.03)
    engine = create_engine(settings.database_url, **kwargs)
    try:
        with TelemetryRuntime(settings, service_name="aiw-worker"), operation("job.execute", job_type="score"):
            with engine.connect() as held:
                assert held.scalar(text("SELECT 1")) == 1
                with pytest.raises(PoolTimeout):
                    engine.connect()
                assert engine.pool.checkedout() == 1
            with engine.connect() as recovered:
                assert recovered.scalar(text("SELECT 2")) == 2
            assert engine.pool.checkedout() == 0
            # Engine disposal recreates the pool and must preserve instrumentation.
            engine.dispose()
            with engine.connect() as recreated:
                assert recreated.scalar(text("SELECT 3")) == 3
    finally:
        engine.dispose()
    if not enabled:
        assert requests == []
        return
    spans = [
        span
        for path, body in requests if path == "/v1/traces"
        for resource in ExportTraceServiceRequest.FromString(body).resource_spans
        for scope in resource.scope_spans for span in scope.spans
    ]
    parent = next(span for span in spans if span.name == "job.execute")
    acquisitions = [span for span in spans if span.name == "db.pool.acquire"]
    assert len(acquisitions) == 4
    assert all(span.parent_span_id == parent.span_id for span in acquisitions)
    assert all(any(a.key == "job.type" and a.value.string_value == "score" for a in span.attributes)
               for span in acquisitions)
    errors = [span for span in acquisitions if span.status.code == 2]
    assert len(errors) == 1
    assert (errors[0].end_time_unix_nano - errors[0].start_time_unix_nano) / 1e9 >= 0.03
    assert not any(span.events or span.status.message for span in acquisitions)
    points = [
        point
        for path, body in requests if path == "/v1/metrics"
        for resource in ExportMetricsServiceRequest.FromString(body).resource_metrics
        for scope in resource.scope_metrics for metric in scope.metrics
        if metric.name == "aiw.operation.duration"
        for point in metric.histogram.data_points
        if any(a.key == "operation" and a.value.string_value == "db.pool.acquire" for a in point.attributes)
    ]
    assert sum(point.count for point in points) == 4
    failed = next(point for point in points if any(a.key == "outcome" and a.value.string_value == "error"
                                                for a in point.attributes))
    assert failed.count == 1
    assert failed.sum >= 0.03


def test_duration_exports_contain_only_samples_since_the_previous_export(collector):
    endpoint, requests = collector
    settings = get_settings().model_copy(update={"telemetry_enabled": True, "telemetry_otlp_endpoint": endpoint})
    attributes = {"operation": "db.query", "outcome": "ok", "job.type": "score"}
    with TelemetryRuntime(settings, service_name="aiw-worker") as runtime:
        runtime.duration.record(1, attributes)
        runtime.meter_provider.force_flush()
        runtime.duration.record(3, attributes)
        runtime.meter_provider.force_flush()
    exported = [
        metric.histogram
        for path, body in requests if path == "/v1/metrics"
        for resource in ExportMetricsServiceRequest.FromString(body).resource_metrics
        for scope in resource.scope_metrics for metric in scope.metrics
        if metric.name == "aiw.operation.duration"
    ]
    assert len(exported) >= 2
    assert [histogram.data_points[0].count for histogram in exported[:2]] == [1, 1]
    assert [histogram.data_points[0].sum for histogram in exported[:2]] == [1, 3]
    assert all(histogram.aggregation_temporality == 1 for histogram in exported)
    exports = run_path(str(Path(__file__).parents[3] / "apps/app/tests/support/otlp_collector.py"))["Exports"]()
    for path, body in requests:
        exports.receive(path, body)
    receipt = exports.check({"jobs": [{"jobType": "score", "traceParent": f"00-{'1' * 32}-{'2' * 16}-01"}]})
    assert receipt["privacyViolations"] == []
    assert receipt["timings"] == [{"jobType": "score", "operation": "db.query", "count": 2, "seconds": 4}]


