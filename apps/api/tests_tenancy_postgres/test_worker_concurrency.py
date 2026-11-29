"""Concurrent worker-slot claims against real PostgreSQL."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.db.session import register_principal_session_listener


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


class _EmptyTenantDatabases:
    def values(self) -> list[object]:
        return []


def test_claim_does_not_update_another_tenants_job(owner_engine, runtime_engine, monkeypatch):
    from app.core.principal_context import with_principal
    from app.models.jobs import JobRunModel
    from app.services import jobs
    from app.services.job_dispatch import worker_principal_for_tenant

    target, other = f"claim-{uuid4()}", f"claim-{uuid4()}"
    own_id, other_id = str(uuid4()), str(uuid4())
    now = datetime.now(timezone.utc)
    with sessionmaker(bind=owner_engine).begin() as db:
        for tenant, job_id in ((target, own_id), (other, other_id)):
            db.add(JobRunModel(id=job_id, tenant_id=tenant, created_by="tester", job_type="memory_reindex",
                target_type="session", target_id=str(uuid4()), status="pending", request_payload={}, created_at=now))
        db.flush()
        other_before = db.execute(select(JobRunModel.__table__).where(JobRunModel.id == other_id)).one()
    factory = sessionmaker(bind=runtime_engine, autoflush=False)
    register_principal_session_listener(factory)
    monkeypatch.setattr(jobs, "get_session_for_current_tenant", factory)
    with with_principal(worker_principal_for_tenant(target)):
        assert jobs._claim_next_job(worker_id="tenant-test", now=now)[:2] == (target, own_id)
        assert jobs._claim_next_job(worker_id="tenant-test", now=now) is None
        with factory.begin() as db:
            updated = db.execute(
                update(JobRunModel)
                .where(JobRunModel.id == other_id)
                .where(JobRunModel.tenant_id == other)
                .values(
                    attempt_count=1,
                    status="running",
                    started_at=now,
                    updated_at=now,
                    next_attempt_at=None,
                    lease_owner="tenant-test",
                    lease_expires_at=now + timedelta(seconds=60),
                )
            )
            assert updated.rowcount == 0
    with sessionmaker(bind=owner_engine)() as db:
        assert db.execute(select(JobRunModel.__table__).where(JobRunModel.id == other_id)).one() == other_before


def test_concurrent_worker_slots_complete_each_job_once(
    owner_engine: Engine,
    runtime_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.services.job_dispatch as job_dispatch
    import app.services.jobs as jobs_mod

    tenant_id = f"tenant_worker_concurrency_{uuid4().hex[:8]}"
    job_ids = [str(uuid4()) for _ in range(8)]
    now = datetime.now(timezone.utc)
    with owner_engine.begin() as conn:
        for job_id in job_ids:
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
                    "id": job_id,
                    "tenant_id": tenant_id,
                    "target_id": str(uuid4()),
                    "payload": json.dumps({}),
                    "now": now,
                },
            )

    factory = sessionmaker(
        bind=runtime_engine,
        autoflush=False,
        autocommit=False,
        future=True,
    )
    register_principal_session_listener(factory)
    monkeypatch.setattr(jobs_mod, "get_session_for_current_tenant", factory)
    monkeypatch.setattr(jobs_mod, "get_session_for_tenant", lambda _tenant_id: factory())
    monkeypatch.setattr(job_dispatch, "SessionLocal", factory)
    monkeypatch.setattr(
        job_dispatch,
        "store",
        SimpleNamespace(tenant_databases=_EmptyTenantDatabases()),
    )
    monkeypatch.setattr(
        job_dispatch,
        "list_tenants_with_pending_jobs",
        lambda: [tenant_id],
    )

    def slow_executor(_job) -> dict[str, bool]:
        time.sleep(0.2)
        return {"ok": True}

    monkeypatch.setattr(jobs_mod, "_execute_job_with_principal", slow_executor)

    def run_slot() -> int:
        processed = 0
        while jobs_mod.process_jobs_once(worker_id="worker-concurrency-test"):
            processed += 1
        return processed

    with ThreadPoolExecutor(max_workers=4) as executor:
        processed_counts = list(executor.map(lambda _slot: run_slot(), range(4)))

    assert sum(processed_counts) == 8
    with owner_engine.connect() as conn:
        jobs = conn.execute(
            text(
                "SELECT id, status, attempt_count, started_at, completed_at "
                "FROM job_runs WHERE tenant_id = :tenant_id ORDER BY id"
            ),
            {"tenant_id": tenant_id},
        ).all()
        attempts = conn.execute(
            text(
                "SELECT job_id, count(*) FROM job_attempts WHERE tenant_id = :tenant_id GROUP BY job_id ORDER BY job_id"
            ),
            {"tenant_id": tenant_id},
        ).all()

    assert len(jobs) == 8
    assert all(job.status == "completed" for job in jobs)
    assert all(job.attempt_count == 1 for job in jobs)
    assert attempts == [(job_id, 1) for job_id in sorted(job_ids)]
    assert any(
        first.started_at < second.completed_at and second.started_at < first.completed_at
        for index, first in enumerate(jobs)
        for second in jobs[index + 1 :]
    )
