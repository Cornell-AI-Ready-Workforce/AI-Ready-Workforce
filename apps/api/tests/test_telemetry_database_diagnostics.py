"""Database metrics through real requests, thread handoffs and PostgreSQL transactions."""

import asyncio
from contextlib import contextmanager
from threading import Barrier
from time import sleep

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.telemetry import TelemetryRuntime, instrument_database, operation
from app.db.session import database_engine_kwargs


@pytest.fixture
def raw_engine():
    settings = get_settings()
    engine = create_engine(settings.database_url, **database_engine_kwargs(settings.database_url))
    yield engine
    engine.dispose()


@pytest.fixture
def engine(raw_engine):
    instrument_database(raw_engine)
    return raw_engine


def test_runtime_connections_do_not_compile_queries(raw_engine):
    with raw_engine.connect() as connection:
        assert connection.scalar(text("SHOW jit")) == "off"


@pytest.fixture
def monitoring(monkeypatch):
    @contextmanager
    def start(*, enabled=True, sampled=True):
        reader = InMemoryMetricReader()
        exporter = InMemorySpanExporter()
        monkeypatch.setattr("app.core.telemetry.OTLPSpanExporter", lambda **kwargs: exporter)
        monkeypatch.setattr("app.core.telemetry.PeriodicExportingMetricReader", lambda *args, **kwargs: reader)
        settings = get_settings().model_copy(update={
            "telemetry_enabled": enabled,
            "telemetry_sample_ratio": 1.0 if sampled else 0.0,
        })
        with TelemetryRuntime(settings, service_name="aiw-api") as runtime:
            yield runtime, reader, exporter
    return start


def points(reader, name="aiw.operation.duration"):
    data = reader.get_metrics_data()
    return [point for resource in data.resource_metrics for scope in resource.scope_metrics
            for metric in scope.metrics if metric.name == name for point in metric.data.data_points] if data else []


def counts(reader):
    return {tuple(point.attributes[key] for key in ("http.route", "http.request.method", "outcome")):
            (point.count, point.sum) for point in points(reader, "aiw.db.queries_per_request")}


def app_with_counts(runtime):
    from app.core.telemetry_request import DatabaseRequestMetricsMiddleware
    app = FastAPI(telemetry=runtime.fastapi_config)
    app.add_middleware(DatabaseRequestMetricsMiddleware, runtime=runtime)
    return app


def test_request_queries_include_zero_and_failed_execution_without_raw_paths(monitoring, engine):
    secret = "private-person@example.test"
    with monitoring() as (runtime, reader, exporter):
        app = app_with_counts(runtime)

        @app.get("/queries/{candidate}")
        def queries(candidate: str):
            with engine.connect() as connection:
                assert connection.scalar(text("SELECT :value"), {"value": candidate}) == candidate
                assert connection.scalar(text("SELECT 2")) == 2
            return {"ok": True}

        @app.get("/failure/{candidate}")
        def failure(candidate: str):
            with engine.connect() as connection:
                connection.execute(text("SELECT 1 / 0"))

        @app.get("/zero")
        def zero():
            return {}

        @app.get("/health")
        def health():
            return {}

        with TestClient(app, raise_server_exceptions=False) as client:
            assert client.get(f"/queries/{secret}?secret={secret}").status_code == 200
            assert client.get(f"/failure/{secret}").status_code == 500
            assert client.get("/zero").status_code == 200
            assert client.get(f"/missing-{secret}").status_code == 404
            assert client.request("PRIVATE_METHOD", f"/missing-{secret}").status_code == 404
            assert client.get("/health").status_code == 200
        assert counts(reader) == {
            ("/queries/{candidate}", "GET", "ok"): (1, 2),
            ("/failure/{candidate}", "GET", "error"): (1, 1),
            ("/zero", "GET", "ok"): (1, 0),
            ("unmatched", "GET", "error"): (1, 0),
            ("unmatched", "OTHER", "error"): (1, 0),
        }
        transactions = {point.attributes["outcome"]: point.count for point in points(reader)
                        if point.attributes["operation"] == "db.transaction"}
        assert transactions == {"ok": 1, "error": 1}
        runtime.tracer_provider.force_flush()
        assert secret not in repr([(s.name, dict(s.attributes)) for s in exporter.get_finished_spans()])
        assert all(set(point.attributes) == {"http.route", "http.request.method", "outcome"}
                   for point in points(reader, "aiw.db.queries_per_request"))


def test_concurrent_request_counts_follow_worker_threads_and_stop_after_response(monitoring, engine):
    barrier = Barrier(2)
    release = asyncio.Event()
    late_work = []

    def query():
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    with monitoring(sampled=False) as (runtime, reader, exporter):
        app = app_with_counts(runtime)

        @app.get("/queries/{count}")
        async def queries(count: int):
            async def late_query():
                await release.wait()
                await run_in_threadpool(query)
            late_work.append(asyncio.create_task(late_query()))
            await run_in_threadpool(barrier.wait, 2)
            for _ in range(count):
                await run_in_threadpool(query)
            return {}

        async def requests():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                responses = await asyncio.gather(client.get("/queries/2"), client.get("/queries/5"))
                assert [response.status_code for response in responses] == [200, 200]
                release.set()
                await asyncio.gather(*late_work)
        asyncio.run(requests())
        point, = points(reader, "aiw.db.queries_per_request")
        assert (point.count, point.sum, point.min, point.max) == (2, 7, 2, 5)
        runtime.tracer_provider.force_flush()
        assert exporter.get_finished_spans() == ()
        assert sum(point.count for point in points(reader) if point.attributes["operation"] == "db.query") == 9


def test_transaction_and_commit_cover_driver_completion_and_do_not_reparent_queries(monitoring, raw_engine, monkeypatch):
    engine = raw_engine
    original = engine.dialect.do_commit

    def slow_commit(connection):
        sleep(0.02)
        original(connection)

    monkeypatch.setattr(engine.dialect, "do_commit", slow_commit)
    # A fresh engine is wrapped once, even if instrumentation is requested again.
    instrument_database(engine)
    instrument_database(engine)
    with monitoring() as (runtime, reader, exporter), operation("job.execute", job_type="score"):
        parent = trace.get_current_span()
        with Session(engine) as session:
            session.execute(text("SELECT 1"))
            sleep(0.02)
            session.commit()
            session.commit()  # Logical no-op: no database commit or transaction sample.
        assert trace.get_current_span() is parent
        durations = {point.attributes["operation"]: point for point in points(reader)}
        assert durations["db.commit"].count == durations["db.transaction"].count == 1
        assert durations["db.commit"].sum >= 0.02
        assert durations["db.transaction"].sum >= durations["db.commit"].sum + 0.02
        runtime.tracer_provider.force_flush()
        database_spans = [s for s in exporter.get_finished_spans() if s.name.startswith("db.")]
        assert {s.name for s in database_spans} == {"db.pool.acquire", "db.query", "db.commit", "db.transaction"}
        assert all(s.parent.span_id == parent.get_span_context().span_id for s in database_spans)
        assert all(not s.events and not s.status.description for s in database_spans)


def test_failed_commit_records_error_once_through_cleanup_and_pool_reuse(monitoring, engine):
    with engine.begin() as connection:
        connection.execute(text("CREATE TEMP TABLE telemetry_deferred (value int UNIQUE DEFERRABLE INITIALLY DEFERRED)"))
    with monitoring() as (runtime, reader, exporter):
        with engine.connect() as connection:
            connection.execute(text("INSERT INTO telemetry_deferred VALUES (1), (1)"))
            with pytest.raises(IntegrityError) as raised:
                connection.commit()
            assert raised.value.orig.sqlstate == "23505"
            assert not [p for p in points(reader) if p.attributes["operation"] == "db.transaction"]
            connection.rollback()
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT count(*) FROM telemetry_deferred")) == 0
        durations = {(point.attributes["operation"], point.attributes["outcome"]): point.count for point in points(reader)}
        assert durations[("db.commit", "error")] == 1
        assert durations[("db.commit", "ok")] == 1
        assert durations[("db.transaction", "error")] == 1
        assert durations[("db.transaction", "ok")] == 1
        assert engine.pool.checkedout() == 0
        runtime.tracer_provider.force_flush()
        assert exporter.get_finished_spans() == ()


@pytest.mark.parametrize("ending", ["rollback", "invalidate"])
def test_transaction_cleanup_includes_rollback_and_invalidation_without_state_leak(monitoring, engine, ending):
    with monitoring(sampled=False) as (_, reader, _):
        connection = engine.connect()
        try:
            connection.execute(text("SELECT 1"))
            if ending == "invalidate":
                connection.invalidate()
            elif ending == "rollback":
                connection.rollback()
        finally:
            connection.close()
        engine.dispose()
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT 1")) == 1
        transaction_points = [p for p in points(reader) if p.attributes["operation"] == "db.transaction"]
        assert sum(p.count for p in transaction_points) == 2
        assert sum(p.count for p in transaction_points if p.attributes["outcome"] == "error") == (
            1 if ending == "invalidate" else 0
        )
        assert engine.pool.checkedout() == 0


def test_rollback_failure_preserves_driver_exception_and_records_cleanup_once(monitoring, raw_engine, monkeypatch):
    # Initialize the dialect before injecting a failure into an application rollback.
    with raw_engine.connect():
        pass
    original = raw_engine.dialect.do_rollback
    driver_error = raw_engine.dialect.dbapi.OperationalError("private rollback diagnostic")
    fail = True

    def rollback(connection):
        nonlocal fail
        original(connection)
        if fail:
            fail = False
            raise driver_error

    monkeypatch.setattr(raw_engine.dialect, "do_rollback", rollback)
    instrument_database(raw_engine)
    with monitoring() as (runtime, reader, exporter), operation("job.execute"):
        with raw_engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            with pytest.raises(DBAPIError) as raised:
                connection.rollback()
            assert raised.value.orig is driver_error
        with raw_engine.begin() as connection:
            connection.execute(text("SELECT 2"))
        transactions = [p for p in points(reader) if p.attributes["operation"] == "db.transaction"]
        assert sum(p.count for p in transactions) == 2
        assert sum(p.count for p in transactions if p.attributes["outcome"] == "error") == 1
        runtime.tracer_provider.force_flush()
        assert not any(s.events or s.status.description for s in exporter.get_finished_spans())


def test_cancelled_request_records_once_and_resets_scope(monitoring, engine):
    with monitoring(sampled=False) as (runtime, reader, _):
        app = app_with_counts(runtime)

        @app.get("/cancel")
        async def cancel():
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            raise asyncio.CancelledError()

        @app.get("/zero")
        async def zero():
            return {}

        async def requests():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                with pytest.raises(asyncio.CancelledError):
                    await client.get("/cancel")
                assert (await client.get("/zero")).status_code == 200
        asyncio.run(requests())
        assert counts(reader) == {
            ("/cancel", "GET", "error"): (1, 1),
            ("/zero", "GET", "ok"): (1, 0),
        }


def test_begin_failure_releases_timing_and_keeps_original_exception(monitoring, raw_engine, monkeypatch):
    original = raw_engine.dialect.do_begin
    failure = RuntimeError("private begin diagnostic")
    fail = True

    def begin(connection):
        nonlocal fail
        if fail:
            fail = False
            raise failure
        return original(connection)

    monkeypatch.setattr(raw_engine.dialect, "do_begin", begin)
    instrument_database(raw_engine)
    with monitoring() as (_, reader, _):
        with raw_engine.connect() as connection:
            with pytest.raises(RuntimeError) as raised:
                connection.begin()
            assert raised.value is failure
        with raw_engine.begin() as connection:
            connection.execute(text("SELECT 1"))
        transactions = [p for p in points(reader) if p.attributes["operation"] == "db.transaction"]
        assert sum(p.count for p in transactions) == 2
        assert sum(p.count for p in transactions if p.attributes["outcome"] == "error") == 1


def test_transaction_can_finish_on_another_thread_without_replacing_parent_context(monitoring, engine):
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import copy_context

    def start():
        connection = engine.connect()
        connection.execute(text("SELECT 1"))
        return connection

    with monitoring() as (runtime, reader, exporter), operation("job.execute", job_type="score"):
        parent = trace.get_current_span()
        with ThreadPoolExecutor(max_workers=1) as executor:
            connection = executor.submit(copy_context().run, start).result()
            executor.submit(connection.close).result()
        assert trace.get_current_span() is parent
        transaction, = [p for p in points(reader) if p.attributes["operation"] == "db.transaction"]
        assert transaction.count == 1 and transaction.attributes["job.type"] == "score"
        runtime.tracer_provider.force_flush()
        span, = [s for s in exporter.get_finished_spans() if s.name == "db.transaction"]
        assert span.parent.span_id == parent.get_span_context().span_id
