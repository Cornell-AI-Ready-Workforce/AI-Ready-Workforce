"""Reserved worker slots and claim ordering on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from queue import Queue
from threading import Event, current_thread
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.principal_context import get_current_principal, with_principal
from app.db import router, session
from app.models.jobs import JobAttemptModel, JobDispatchSummaryModel, JobRunModel
from app.repositories.store import store
from app.services import job_dispatch, jobs
from app.services.job_types import JobType
from app.workers import main as worker

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

MODEL_FREE_JOBS = ("send_email", "research_export", "session_timebox_sweep", "assessment_autorevoke")


@pytest.fixture
def enqueue_job(owner_engine):
    ids = []

    def enqueue(tenant_id, job_type, *, age=0):
        job_id = str(uuid4())
        ids.append(job_id)
        with sessionmaker(bind=owner_engine).begin() as db:
            db.add(JobRunModel(
                id=job_id, tenant_id=tenant_id, created_by="tester", job_type=job_type,
                target_type="session", target_id=str(uuid4()), status="pending",
                request_payload={}, created_at=datetime.now(timezone.utc) - timedelta(seconds=age),
            ))
        return job_id

    yield enqueue

    with owner_engine.begin() as db:
        db.execute(delete(JobAttemptModel).where(JobAttemptModel.job_id.in_(ids)))
        db.execute(delete(JobRunModel).where(JobRunModel.id.in_(ids)))


@pytest.mark.parametrize("isolated", [False, True], ids=["shared", "isolated"])
def test_reserved_slot_claims_chat_while_general_slots_run_scores(
    enqueue_job, owner_engine, runtime_engine, runtime_role_url, tmp_path, monkeypatch, isolated,
):
    tenant_id, other_tenant = str(uuid4()), str(uuid4())
    score_ids = {enqueue_job(tenant_id, "score", age=10) for _ in range(3)}
    other_chat = enqueue_job(other_tenant, "feedback_chat_reply", age=30)

    shared_engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'control.db'}") if isolated else runtime_engine
    if isolated:
        JobDispatchSummaryModel.__table__.create(shared_engine)
    monkeypatch.setattr(session, "engine", shared_engine)
    monkeypatch.setattr(job_dispatch, "SessionLocal", sessionmaker(bind=shared_engine))
    monkeypatch.setattr(router, "_is_isolated", lambda target: isolated and target == tenant_id)
    monkeypatch.setattr(store, "tenant_databases", {
        tenant_id: {"tenant_id": tenant_id, "connection_url": runtime_role_url},
    } if isolated else {})
    # The harness shares a database across tests. Poll only the target tenant,
    # leaving the foreign job in the database to exercise RLS during the claim.
    discover = job_dispatch.list_tenants_with_pending_jobs
    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs",
                        lambda: [tenant for tenant in discover(limit=None) if tenant == tenant_id])

    def claim_session():
        principal = get_current_principal()
        assert principal == job_dispatch.worker_principal_for_tenant(tenant_id)
        return router.get_session_for_current_tenant()

    monkeypatch.setattr(jobs, "get_session_for_current_tenant", claim_session)

    poll_interval = 0.2
    monkeypatch.setenv("AIW_WORKER_INTERACTIVE_SLOTS", "1")
    settings = Settings(
        database_url=runtime_role_url, worker_concurrency=3,
        worker_heartbeat_file=str(tmp_path / "heartbeat"), worker_poll_interval_seconds=poll_interval,
    )
    for name in ("touch_worker_heartbeat", "_emit_job_queue_metrics",
                 "enqueue_assessment_autorevoke_jobs", "enqueue_session_timebox_sweep_jobs"):
        monkeypatch.setattr(worker, name, lambda *args, **kwargs: None)

    started = Queue()
    reserved_poll = Event()
    release_scores = Event()
    stop = Event()
    process_jobs_once = jobs.process_jobs_once

    def dispatch(**kwargs):
        did_work = process_jobs_once(**kwargs)
        if current_thread().name == "worker-slot-1" and not did_work:
            reserved_poll.set()
        return did_work

    def execute(job):
        name = current_thread().name
        started.put((job.id, job.job_type, name, get_current_principal()))
        if job.job_type == "score":
            if name == "worker-slot-1":
                reserved_poll.set()
            assert release_scores.wait(10)
        return {"ok": True}

    monkeypatch.setattr(worker, "process_jobs_once", dispatch)
    for job_type in ("score", "feedback_chat_reply"):
        monkeypatch.setitem(jobs.JOB_TYPES, job_type, replace(jobs.JOB_TYPES[job_type], run=execute))
    for job_type in MODEL_FREE_JOBS:
        # Without the callbacks of the real job, which read its result.
        monkeypatch.setitem(jobs.JOB_TYPES, job_type, JobType(job_type, execute))

    router.clear_engine_cache()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(worker._run_worker, settings, once=False, stop_event=stop)
            try:
                general = [started.get(timeout=5) for _ in range(2)]
                assert reserved_poll.wait(timeout=5)
                assert {name for _, _, name, _ in general} == {"worker-slot-2", "worker-slot-3"}
                assert all(job_id in score_ids and kind == "score" for job_id, kind, _, _ in general)
                assert started.empty(), "reserved slot took a score or another tenant's chat"
                chat = enqueue_job(tenant_id, "feedback_chat_reply")
                # The injected-clock test checks the exact deadline. This timeout
                # leaves room for CI scheduling while the general slots stay busy.
                job_id, kind, name, principal = started.get(timeout=2)
                assert (job_id, kind, name) == (chat, "feedback_chat_reply", "worker-slot-1")
                assert (principal.tenant_id, principal.actor_type) == (tenant_id, "worker")
                for kind in MODEL_FREE_JOBS:
                    job_id = enqueue_job(tenant_id, kind)
                    assert started.get(timeout=2)[:3] == (job_id, kind, "worker-slot-4")
                with sessionmaker(bind=owner_engine)() as db:
                    assert db.get(JobRunModel, other_chat).attempt_count == 0
                    assert all(db.get(JobRunModel, job_id).status == "running" for job_id, *_ in general)
                    remaining_score = score_ids - {job_id for job_id, *_ in general}
                    assert db.get(JobRunModel, remaining_score.pop()).attempt_count == 0
            finally:
                stop.set()
                release_scores.set()
            running.result(timeout=10)
    finally:
        router.clear_engine_cache()
        if isolated:
            shared_engine.dispose()


def test_general_claim_order_is_chat_then_export_then_older_score(enqueue_job, runtime_engine, monkeypatch):
    tenant_id = str(uuid4())
    score = enqueue_job(tenant_id, "score", age=20)
    export = enqueue_job(tenant_id, "research_export", age=10)
    chat = enqueue_job(tenant_id, "feedback_chat_reply")
    monkeypatch.setattr(session, "engine", runtime_engine)
    monkeypatch.setattr(router, "_is_isolated", lambda _tenant: False)
    with with_principal(job_dispatch.worker_principal_for_tenant(tenant_id)):
        claimed = [jobs._claim_next_job(worker_id="general", now=datetime.now(timezone.utc)) for _ in range(3)]
    assert [claim[1] for claim in claimed if claim] == [chat, export, score]
