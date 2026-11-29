from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.principal_context import get_current_principal
from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.jobs import JobAttemptModel, JobRunModel
from app.models.organizations import OrganizationModel
from app.services import assessment_autorevoke
from app.core import assessment_runs_common as run_common
from app.services.job_queue_metrics import collect_job_queue_slo_metrics, FAILED_PERMANENT_METRIC
from app.services.jobs import process_jobs_once
from app.repositories.runtime import session_repository
from app.repositories.store import store
from test_study_entry import provisioned_second_attempt as _provisioned_second_attempt
from assessment_run_helpers import freeze_run_time

provisioned_second_attempt = _provisioned_second_attempt


def test_enqueue_continues_after_first_tenant_routing_failure(client, monkeypatch, caplog):
    from app.services.org_directory import ensure_organization

    tenant_id = "a_autorevoke_unroutable"
    ensure_organization(tenant_id, slug="autorevoke-unroutable")
    store.tenant_configs[tenant_id] = {**store.tenant_configs[tenant_id], "isolation_tier": "isolated_data"}
    tenants = assessment_autorevoke._organization_ids()
    assert tenants[0] == tenant_id
    monkeypatch.setattr(assessment_autorevoke.logger, "disabled", False)

    with pytest.raises(RuntimeError, match="assessment_autorevoke_enqueue_failures:1"):
        assessment_autorevoke.enqueue_assessment_autorevoke_jobs()

    with SessionLocal() as db:
        jobs = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "assessment_autorevoke")).all()
        assert len(jobs) == len(tenants) - 1
        assert {job.tenant_id for job in jobs} == set(tenants[1:])
    failures = [record for record in caplog.records if record.name == assessment_autorevoke.logger.name]
    assert [record.message for record in failures] == [
        f"assessment_autorevoke_enqueue_failed tenant_id={tenant_id} error_class=TenantRoutingError",
    ]
    assert failures[0].exc_info is None


def test_four_workers_enqueue_once_per_tenant_utc_hour(client):
    from app.services.org_directory import ensure_organization

    ensure_organization("tenant_" + "a" * 93, slug="autorevoke-long-tenant")
    now = datetime.now(timezone.utc)
    barrier = Barrier(4)

    def enqueue():
        barrier.wait(timeout=5)
        return assessment_autorevoke.enqueue_assessment_autorevoke_jobs(now=now)

    with SessionLocal() as db:
        tenants = set(db.scalars(select(OrganizationModel.id)))
    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(pool.map(lambda _: enqueue(), range(4)))
    assert sum(counts) == len(tenants)
    with SessionLocal() as db:
        jobs = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "assessment_autorevoke")).all()
        assert {job.tenant_id for job in jobs} == tenants
        assert len(jobs) == len(tenants)
        assert all(job.max_attempts == get_settings().worker_max_attempts_default for job in jobs)
        ids = {job.id for job in jobs}
        for job in jobs:
            job.status = "completed"
        db.commit()
    # Cache eviction or a process restart cannot create a second completed job.
    assert assessment_autorevoke.enqueue_assessment_autorevoke_jobs(now=now.astimezone(timezone(timedelta(hours=-4)))) == 0
    assert assessment_autorevoke.enqueue_assessment_autorevoke_jobs(now=now + timedelta(hours=1)) == len(tenants)
    with SessionLocal() as db:
        jobs = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "assessment_autorevoke")).all()
        assert len(jobs) == 2 * len(tenants)
        assert all(job.status == "completed" for job in jobs if job.id in ids)


def test_queued_sweep_runs_with_stored_tenant_and_retries_to_failure(
    client, provisioned_second_attempt, monkeypatch,
):
    journey = provisioned_second_attempt
    future = run_common._parse_datetime(store.assessment_participants[UUID(journey["first_participant_id"])]["launched_at"]) + timedelta(hours=24)
    freeze_run_time(monkeypatch, lambda: future)
    monkeypatch.setattr(get_settings(), "worker_max_attempts_default", 2)
    with SessionLocal() as db:
        # Bad Task 1 data also makes Task 2 invalid, exercising aggregate failures
        # through the real job dispatcher, lease, and retry path.
        db.get(AssessmentParticipantModel, journey["first_participant_id"]).launched_at = None
        db.commit()
    assessment_autorevoke.enqueue_assessment_autorevoke_jobs()
    with SessionLocal() as db:
        job = db.scalar(select(JobRunModel).where(JobRunModel.job_type == "assessment_autorevoke", JobRunModel.tenant_id == "tenant_a"))
        job_id = job.id
        job.request_payload = {"tenant_id": "tenant_b"}
        db.commit()
    real_sweep = assessment_autorevoke.autorevoke_current_tenant
    principals = []

    def tracked_sweep():
        principals.append(get_current_principal())
        return real_sweep()

    monkeypatch.setattr(assessment_autorevoke, "autorevoke_current_tenant", tracked_sweep)
    for attempt in (1, 2):
        # Other organizations can have due jobs from the same discovery pass.
        for _ in range(10):
            assert process_jobs_once(worker_id="autorevoke-test")
            with SessionLocal() as db:
                job = db.get(JobRunModel, job_id)
                if job.attempt_count == attempt:
                    break
        with SessionLocal() as db:
            job = db.get(JobRunModel, job_id)
            assert job.status == ("retrying" if attempt == 1 else "failed_permanent")
            assert job.error_code == "internal_error"
            assert job.error_detail == "assessment_autorevoke_participant_failures; error_class=AssessmentAutorevokeError"
            assert job.lease_owner is None
            assert job.lease_expires_at is None
            if attempt == 1:
                assert job.next_attempt_at > job.updated_at
                job.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                db.commit()
    assert all(p.actor_type == "worker" for p in principals)
    assert len([p for p in principals if p.tenant_id == "tenant_a"]) == 2
    with SessionLocal() as db:
        attempts = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == job_id)).all()
        assert len(attempts) == 2
    assert collect_job_queue_slo_metrics("tenant_a")[FAILED_PERMANENT_METRIC] == 1
    assert session_repository.get_session(UUID(journey["first_session_id"])).status != "void"


def test_queued_sweep_completes_and_persists_revokes(client, provisioned_second_attempt, monkeypatch):
    journey = provisioned_second_attempt
    future = run_common._parse_datetime(store.assessment_participants[UUID(journey["first_participant_id"])]["launched_at"]) + timedelta(hours=24)
    freeze_run_time(monkeypatch, lambda: future)
    assessment_autorevoke.enqueue_assessment_autorevoke_jobs()
    for _ in range(10):
        if not process_jobs_once(worker_id="autorevoke-test"):
            break
    with SessionLocal() as db:
        jobs = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "assessment_autorevoke")).all()
        assert jobs and all(job.status == "completed" for job in jobs)
        assert sum(job.result_payload["revoked"] for job in jobs) == 2
    assert store.assessment_participants[UUID(journey["second_participant_id"])]["revoked_at"]
    assert session_repository.get_session(UUID(journey["first_session_id"])).status == "void"
