"""Job-lease renewal and reclaim races against real PostgreSQL."""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.db.session import register_principal_session_listener


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


class _EmptyTenantDatabases:
    def values(self) -> list[object]:
        return []


def _seed_target_and_dispatch_sentinel(
    owner_engine: Engine,
    *,
    tenant_id: str,
) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    target_job_id = str(uuid4())
    sentinel_job_id = str(uuid4())
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO job_runs (
                    id, tenant_id, created_by, job_type, target_type, target_id,
                    status, request_payload, attempt_count, max_attempts,
                    created_at, updated_at, next_attempt_at
                ) VALUES (
                    :id, :tenant_id, 'tester', 'memory_reindex', 'session', :target_id,
                    'pending', CAST(:payload AS json), 0, 3, :now, :now, :now
                )
                """
            ),
            {
                "id": target_job_id,
                "tenant_id": tenant_id,
                "target_id": str(uuid4()),
                "payload": json.dumps({}),
                "now": now,
            },
        )
        # Keep a same-tenant non-due row beside the target. This exercises the
        # real ready-job predicate while the summary trigger tracks both rows.
        conn.execute(
            text(
                """
                INSERT INTO job_runs (
                    id, tenant_id, created_by, job_type, target_type, target_id,
                    status, request_payload, attempt_count, max_attempts,
                    created_at, updated_at, next_attempt_at
                ) VALUES (
                    :id, :tenant_id, 'tester', 'memory_reindex', 'session', :target_id,
                    'retrying', CAST(:payload AS json), 1, 3, :now, :now, :next_attempt
                )
                """
            ),
            {
                "id": sentinel_job_id,
                "tenant_id": tenant_id,
                "target_id": str(uuid4()),
                "payload": json.dumps({}),
                "now": now,
                "next_attempt": now + timedelta(days=1),
            },
        )
    return target_job_id, sentinel_job_id


def _wire_runtime_worker_engine(
    *,
    runtime_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Engine, str]:
    import app.services.job_dispatch as job_dispatch
    import app.services.jobs as jobs_mod

    application_name = f"lease-heartbeat-{secrets.token_hex(4)}"
    worker_engine = create_engine(
        runtime_engine.url,
        connect_args={"application_name": application_name},
        future=True,
    )
    factory = sessionmaker(
        bind=worker_engine,
        autoflush=False,
        autocommit=False,
        future=True,
    )
    register_principal_session_listener(factory)

    monkeypatch.setattr(jobs_mod, "get_session_for_current_tenant", factory)
    monkeypatch.setattr(
        jobs_mod,
        "get_session_for_tenant",
        lambda _tenant_id: factory(),
    )
    monkeypatch.setattr(job_dispatch, "SessionLocal", factory)
    monkeypatch.setattr(
        job_dispatch,
        "store",
        SimpleNamespace(tenant_databases=_EmptyTenantDatabases()),
    )
    return worker_engine, application_name


def _limit_dispatch_to_tenant(
    *,
    tenant_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.services.job_dispatch as job_dispatch

    # The Postgres harness database is session-scoped, so prior modules can
    # intentionally leave pending jobs behind. Keep discovery deterministic for
    # this race while process_jobs_once still runs the real tenant-scoped claim.
    monkeypatch.setattr(
        job_dispatch,
        "list_tenants_with_pending_jobs",
        lambda: [tenant_id],
    )


@pytest.fixture()
def runtime_worker_wiring(
    runtime_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[Engine, str]]:
    worker_engine, application_name = _wire_runtime_worker_engine(
        runtime_engine=runtime_engine,
        monkeypatch=monkeypatch,
    )
    try:
        yield worker_engine, application_name
    finally:
        worker_engine.dispose()


def _wait_until(predicate, *, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        threading.Event().wait(0.05)
    raise AssertionError("condition was not met before the deadline")


def _job_row(owner_engine: Engine, job_id: str):
    with owner_engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT status, attempt_count, lease_owner, lease_expires_at, "
                "result_payload FROM job_runs WHERE id = :id"
            ),
            {"id": job_id},
        ).one()


def _heartbeat_threads(job_id: str) -> list[threading.Thread]:
    prefix = f"job-lease-heartbeat-{job_id}-"
    return [thread for thread in threading.enumerate() if thread.name.startswith(prefix)]


def test_slow_job_lease_renewal_prevents_postgres_reclaim(
    owner_engine: Engine,
    runtime_worker_wiring: tuple[Engine, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.services.jobs as jobs_mod
    from app.core.config import get_settings

    tenant_id = f"tenant_lease_{secrets.token_hex(3)}"
    job_id, _sentinel_id = _seed_target_and_dispatch_sentinel(
        owner_engine,
        tenant_id=tenant_id,
    )
    _worker_engine, application_name = runtime_worker_wiring
    _limit_dispatch_to_tenant(tenant_id=tenant_id, monkeypatch=monkeypatch)
    monkeypatch.setattr(get_settings(), "worker_lease_seconds", 0.6)

    handler_started = threading.Event()
    release_handler = threading.Event()
    stop_hungry_worker = threading.Event()
    executions: list[str | None] = []
    execution_lock = threading.Lock()
    worker_results: dict[str, list[bool]] = {"a": [], "b": []}
    errors: list[BaseException] = []

    def slow_executor(job) -> dict[str, str]:
        with execution_lock:
            executions.append(job.lease_owner)
        if job.lease_owner == "worker-a":
            handler_started.set()
            if not release_handler.wait(timeout=15):
                raise TimeoutError("worker A handler was not released")
        return {"executed_by": str(job.lease_owner)}

    monkeypatch.setattr(jobs_mod, "_execute_job_with_principal", slow_executor)

    def worker_a() -> None:
        try:
            worker_results["a"].append(jobs_mod.process_jobs_once(worker_id="worker-a"))
        except BaseException as exc:  # Surface thread failures.
            errors.append(exc)

    def hungry_worker_b() -> None:
        try:
            while not stop_hungry_worker.wait(0.03):
                worker_results["b"].append(
                    jobs_mod.process_jobs_once(worker_id="worker-b")
                )
        except BaseException as exc:  # Surface thread failures.
            errors.append(exc)

    thread_a = threading.Thread(target=worker_a, name="pg-lease-worker-a")
    thread_b = threading.Thread(target=hungry_worker_b, name="pg-lease-worker-b")
    thread_a.start()
    try:
        assert handler_started.wait(timeout=10), "worker A never entered its handler"
        initial_expiry = _job_row(owner_engine, job_id).lease_expires_at
        assert initial_expiry is not None

        _wait_until(
            lambda: _job_row(owner_engine, job_id).lease_expires_at > initial_expiry
        )
        with owner_engine.connect() as conn:
            idle_in_transaction = conn.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() "
                    "AND application_name = :app "
                    "AND state = 'idle in transaction'"
                ),
                {"app": application_name},
            ).scalar_one()
            renewed_expiry, summary_expiry = conn.execute(
                text(
                    "SELECT j.lease_expires_at, s.earliest_lease_expires_at "
                    "FROM job_runs j JOIN job_dispatch_summary s "
                    "ON s.tenant_id = j.tenant_id "
                    "WHERE j.id = :job_id"
                ),
                {"job_id": job_id},
            ).one()
        assert idle_in_transaction == 0
        assert summary_expiry == renewed_expiry

        thread_b.start()
        # Keep A running and B hungry beyond two complete original lease windows.
        _wait_until(lambda: datetime.now(timezone.utc) > initial_expiry + timedelta(seconds=0.7))
        _wait_until(lambda: len(worker_results["b"]) >= 5)
        assert not any(worker_results["b"])
        assert executions == ["worker-a"]
    finally:
        stop_hungry_worker.set()
        release_handler.set()
        if thread_b.ident is not None:
            thread_b.join(timeout=10)
        thread_a.join(timeout=10)

    assert not thread_a.is_alive() and not thread_b.is_alive()
    assert not errors, f"worker thread failures: {errors}"
    assert worker_results["a"] == [True]
    assert not _heartbeat_threads(job_id)

    row = _job_row(owner_engine, job_id)
    assert row.status == "completed"
    assert row.attempt_count == 1
    assert row.lease_owner is None
    assert row.result_payload == {"executed_by": "worker-a"}
    with owner_engine.connect() as conn:
        attempts = conn.execute(
            text(
                "SELECT attempt_no, status FROM job_attempts "
                "WHERE job_id = :job_id ORDER BY attempt_no"
            ),
            {"job_id": job_id},
        ).all()
    assert attempts == [(1, "completed")]


def test_postgres_claim_query_uses_skip_locked(
    owner_engine: Engine,
    runtime_worker_wiring: tuple[Engine, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.services.jobs as jobs_mod

    tenant_id = f"tenant_claim_{secrets.token_hex(3)}"
    _seed_target_and_dispatch_sentinel(owner_engine, tenant_id=tenant_id)
    worker_engine, _application_name = runtime_worker_wiring
    _limit_dispatch_to_tenant(tenant_id=tenant_id, monkeypatch=monkeypatch)
    monkeypatch.setattr(
        jobs_mod,
        "_execute_job_with_principal",
        lambda _job: {"ok": True},
    )
    statements: list[str] = []

    def capture_sql(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(worker_engine, "before_cursor_execute", capture_sql)
    try:
        assert jobs_mod.process_jobs_once(worker_id="worker-skip-locked") is True
    finally:
        event.remove(worker_engine, "before_cursor_execute", capture_sql)

    claim_statements = [
        statement
        for statement in statements
        if "FROM job_runs" in statement and "LIMIT" in statement
    ]
    assert claim_statements
    assert any("FOR UPDATE SKIP LOCKED" in statement for statement in claim_statements)


def test_reclaim_after_heartbeat_stops_fences_stale_completion(
    owner_engine: Engine,
    runtime_worker_wiring: tuple[Engine, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.services.jobs as jobs_mod
    from app.core.config import get_settings

    tenant_id = f"tenant_reclaim_{secrets.token_hex(3)}"
    job_id, _sentinel_id = _seed_target_and_dispatch_sentinel(
        owner_engine,
        tenant_id=tenant_id,
    )
    _worker_engine, _application_name = runtime_worker_wiring
    _limit_dispatch_to_tenant(tenant_id=tenant_id, monkeypatch=monkeypatch)
    monkeypatch.setattr(get_settings(), "worker_lease_seconds", 0.5)
    # Model worker A's process ceasing renewal while its already-running handler
    # later returns. Worker B must reclaim; A's existing terminal fence must win.
    monkeypatch.setattr(jobs_mod._JobLeaseHeartbeat, "_run", lambda _self: None)

    handler_a_started = threading.Event()
    release_handler_a = threading.Event()
    worker_b_completed = threading.Event()
    executions: list[str | None] = []
    execution_lock = threading.Lock()
    results: dict[str, list[bool]] = {"a": [], "b": []}
    errors: list[BaseException] = []

    def executor(job) -> dict[str, str]:
        with execution_lock:
            executions.append(job.lease_owner)
        if job.lease_owner == "worker-a":
            handler_a_started.set()
            if not release_handler_a.wait(timeout=15):
                raise TimeoutError("worker A handler was not released")
        return {"executed_by": str(job.lease_owner)}

    monkeypatch.setattr(jobs_mod, "_execute_job_with_principal", executor)

    def worker_a() -> None:
        try:
            results["a"].append(jobs_mod.process_jobs_once(worker_id="worker-a"))
        except BaseException as exc:
            errors.append(exc)

    def worker_b() -> None:
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                did_work = jobs_mod.process_jobs_once(worker_id="worker-b")
                if did_work:
                    results["b"].append(True)
                    worker_b_completed.set()
                    return
                threading.Event().wait(0.03)
            raise TimeoutError("worker B never reclaimed the expired lease")
        except BaseException as exc:
            errors.append(exc)

    thread_a = threading.Thread(target=worker_a, name="pg-stale-worker-a")
    thread_b = threading.Thread(target=worker_b, name="pg-reclaim-worker-b")
    # Capture aiw.jobs records with a dedicated handler instead of caplog, and
    # re-enable the logger for the capture window: this harness's alembic
    # fileConfig runs with disable_existing_loggers, so when the SQLite tests/
    # tree is co-collected it has already imported app.services.jobs and the
    # "aiw.jobs" logger gets disabled=True — records are then dropped before
    # ANY handler (caplog or otherwise), making the assertion
    # invocation-dependent. Save/restore both level and disabled.
    captured_records: list[logging.LogRecord] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured_records.append(record)

    jobs_logger = logging.getLogger("aiw.jobs")
    list_handler = _ListHandler(level=logging.INFO)
    previous_level = jobs_logger.level
    previous_disabled = jobs_logger.disabled
    jobs_logger.addHandler(list_handler)
    jobs_logger.disabled = False
    if jobs_logger.level > logging.INFO or jobs_logger.level == logging.NOTSET:
        jobs_logger.setLevel(logging.INFO)
    try:
        thread_a.start()
        try:
            assert handler_a_started.wait(timeout=10)
            thread_b.start()
            assert worker_b_completed.wait(timeout=10)
        finally:
            release_handler_a.set()
            if thread_b.ident is not None:
                thread_b.join(timeout=10)
            thread_a.join(timeout=10)
    finally:
        jobs_logger.removeHandler(list_handler)
        jobs_logger.setLevel(previous_level)
        jobs_logger.disabled = previous_disabled

    assert not thread_a.is_alive() and not thread_b.is_alive()
    assert not errors, f"worker thread failures: {errors}"
    assert results == {"a": [True], "b": [True]}
    assert executions == ["worker-a", "worker-b"]
    assert not _heartbeat_threads(job_id)

    row = _job_row(owner_engine, job_id)
    assert row.status == "completed"
    assert row.attempt_count == 2
    assert row.lease_owner is None
    assert row.result_payload == {"executed_by": "worker-b"}

    superseded_logs = []
    for record in captured_records:
        try:
            payload = json.loads(record.getMessage())
        except (TypeError, ValueError):
            continue
        if (
            payload.get("event") == "job_write_skipped_superseded"
            and payload.get("job_id") == job_id
        ):
            superseded_logs.append(payload)
    assert len(superseded_logs) == 1
