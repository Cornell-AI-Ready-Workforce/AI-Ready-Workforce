"""Job seam failure contract: lock order, ownership, cleanup, and email commits.

Uses process_jobs_once with PostgreSQL and forced RLS.
Run with the PostgreSQL harness: uv run pytest apps/api/tests_tenancy_postgres/test_job_failure_sequence.py
"""

from datetime import datetime, timedelta, timezone
import json
import logging
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, inspect, select, text
from sqlalchemy.orm import sessionmaker

from app.db.session import register_principal_session_listener
from app.models.email import EmailDeliveryModel
from app.models.jobs import JobAttemptModel, JobRunModel
from app.models.sessions import SessionModel
from app.services import email_deliveries, job_dispatch, jobs
from app.services import score_job_setup as setup
from app.services import send_email_job
from .test_score_history_append_only import _seed_session

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.fixture
def runner(owner_engine, runtime_engine, monkeypatch):
    tenant = f"failure-{uuid4()}"
    factory = sessionmaker(bind=runtime_engine, autoflush=False)
    register_principal_session_listener(factory)
    monkeypatch.setattr(jobs, "get_session_for_current_tenant", factory)
    monkeypatch.setattr(jobs, "get_session_for_tenant", lambda _tenant: factory())
    monkeypatch.setattr(email_deliveries, "get_session_for_tenant", lambda _tenant: factory())
    # Discovery is limited to this test; claims and failure writes use real RLS sessions.
    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs", lambda: [tenant])
    now = datetime.now(timezone.utc)
    job_id, session_id, delivery_id = (str(uuid4()) for _ in range(3))

    def seed(job_type, *, attempts=0, max_attempts=1):
        payload = {"session_id": session_id} if job_type == "score" else {
            "delivery_id": delivery_id, "request_id": "sequence-request",
        }
        if job_type == "score":
            _seed_session(owner_engine, tenant, session_id)
        with sessionmaker(bind=owner_engine)() as db:
            if job_type == "score":
                db.get(SessionModel, session_id).final_response = "pending input"
            db.add(JobRunModel(
                id=job_id, tenant_id=tenant, created_by="worker", job_type=job_type,
                target_type="session", target_id=session_id, status="pending",
                request_payload=payload, attempt_count=attempts, max_attempts=max_attempts,
                created_at=now, updated_at=now, next_attempt_at=now,
            ))
            db.commit()
            if job_type == "send_email":
                db.add(EmailDeliveryModel(
                    id=delivery_id, tenant_id=tenant, kind="org_invite", org_invite_id=str(uuid4()),
                    recipient_email="synthetic@example.test", status="queued", attempts=0,
                    idempotency_key=str(uuid4()), job_id=job_id, reserved_token_hash="0" * 64,
                    queued_at=now, created_at=now, updated_at=now,
                ))
                db.commit()

    def read():
        with sessionmaker(bind=owner_engine, expire_on_commit=False)() as db:
            return (db.get(JobRunModel, job_id), db.get(SessionModel, session_id),
                    db.get(EmailDeliveryModel, delivery_id), db.scalars(select(JobAttemptModel).where(
                        JobAttemptModel.job_id == job_id).order_by(JobAttemptModel.attempt_no)).all())

    return SimpleNamespace(seed=seed, read=read, tenant=tenant, job_id=job_id, session_id=session_id,
                           delivery_id=delivery_id, owner=owner_engine, runtime=runtime_engine)


@pytest.mark.parametrize("superseded", [False, True])
def test_score_failure_locks_session_before_job_and_cleans_after_terminal_fields(
    runner, monkeypatch, caplog, superseded,
):
    runner.seed("score")
    caplog.set_level(logging.INFO, logger="aiw.jobs")
    sequence = []
    failing = False
    cleanup_transactions = []

    def fail(_session_id):
        nonlocal failing
        if superseded:
            with runner.owner.begin() as conn:
                conn.execute(text("UPDATE job_runs SET attempt_count = 2 WHERE id = :id"), {"id": runner.job_id})
        failing = True
        raise ValueError("case_not_found:private input")

    def sql(_conn, _cursor, statement, _parameters, _context, _many):
        if failing and "FOR UPDATE" in statement:
            if "FROM sessions" in statement:
                sequence.append("SESSION")
            elif "FROM job_runs" in statement:
                sequence.append("JOB")

    def clear_input(target, value, _old, _initiator):
        if target.id != runner.session_id or value is not None:
            return
        db = inspect(target).session
        job = db.get(JobRunModel, runner.job_id)
        assert job.status == "failed_permanent"
        assert job.completed_at is not None and job.next_attempt_at is None
        assert job.result_payload["error_code"] == "validation_error"
        # Error/lease/attempt fields follow cleanup in the existing transaction.
        assert job.error_code is None and job.lease_owner == "sequence"
        cleanup_transactions.append(db.get_transaction())
        sequence.append("cleanup")

    def committed(db):
        if cleanup_transactions and db.get_transaction() is cleanup_transactions[-1]:
            sequence.append("commit")

    monkeypatch.setattr(setup.session_repository, "get_session", fail)
    event.listen(runner.runtime, "before_cursor_execute", sql)
    event.listen(SessionModel.final_response, "set", clear_input)
    from sqlalchemy.orm import Session
    event.listen(Session, "before_commit", committed)
    try:
        assert jobs.process_jobs_once(worker_id="sequence")
    finally:
        event.remove(runner.runtime, "before_cursor_execute", sql)
        event.remove(SessionModel.final_response, "set", clear_input)
        event.remove(Session, "before_commit", committed)
    job, session, _, attempts = runner.read()
    assert sequence == (["SESSION", "JOB"] if superseded else ["SESSION", "JOB", "cleanup", "commit"])
    if superseded:
        assert job.status == "running" and job.attempt_count == 2
        assert job.result_payload is None and job.error_code is None and job.completed_at is None
        assert session.final_response == "pending input"
        assert attempts[0].status == "running" and attempts[0].error_code is None
        diagnostic = next(json.loads(record.message) for record in caplog.records
                          if '"event": "job_write_skipped_superseded"' in record.message)
        assert diagnostic["error_code"] == "validation_error"
        assert diagnostic["error_detail"] is None  # Score diagnostics remain redacted in logs.
    else:
        assert job.status == "failed_permanent" and attempts[0].status == "failed"
        assert session.final_response is None and job.result_payload["pending_scoring_input_cleared"] is True
        assert attempts[0].error_detail == job.error_detail == "case_not_found; not_found; error_class=ValueError"


@pytest.mark.parametrize("superseded", [False, True])
def test_email_failure_logs_then_marks_delivery_before_terminal_job_write(runner, monkeypatch, caplog, superseded):
    runner.seed("send_email")
    caplog.set_level(logging.INFO, logger="aiw.jobs")
    sequence = []
    original_log = send_email_job.log_email_delivery_attempt_failure
    original_mark = send_email_job.mark_delivery_failure

    def fail(**_kwargs):
        if superseded:
            with runner.owner.begin() as conn:
                conn.execute(text("UPDATE job_runs SET attempt_count = 2 WHERE id = :id"), {"id": runner.job_id})
        raise RuntimeError("unexpected private input")

    def logged(exc, **kwargs):
        sequence.append("diagnostic")
        return original_log(exc, **kwargs)

    def mark(**kwargs):
        sequence.append("mark")
        job, _, delivery, _ = runner.read()
        assert job.status == "running" and job.error_code is None and delivery.status == "queued"
        assert kwargs["terminal"] is True and kwargs["only_if_queued"] is True
        result = original_mark(**kwargs)
        assert runner.read()[2].status == "failed"  # The delivery transaction already committed.
        sequence.append("delivery_committed")
        return result

    def terminal(target, value, _old, _initiator):
        if target.id == runner.job_id and value == "failed_permanent":
            sequence.append("terminal_fields")
            assert runner.read()[2].status == "failed"

    monkeypatch.setattr(send_email_job, "begin_delivery_attempt", fail)
    monkeypatch.setattr(send_email_job, "log_email_delivery_attempt_failure", logged)
    monkeypatch.setattr(send_email_job, "mark_delivery_failure", mark)
    event.listen(JobRunModel.status, "set", terminal)
    try:
        assert jobs.process_jobs_once(worker_id="sequence")
    finally:
        event.remove(JobRunModel.status, "set", terminal)
    job, _, delivery, attempts = runner.read()
    delivery_diagnostic = next(json.loads(record.message) for record in caplog.records
                               if '"event": "email_delivery_attempt_failed"' in record.message)
    assert delivery_diagnostic["error_class"] == "RuntimeError"
    assert "private input" not in caplog.text
    if superseded:
        assert sequence == ["diagnostic"]
        assert job.status == "running" and job.result_payload is None and job.error_code is None
        assert delivery.status == "queued" and attempts[0].status == "running"
        diagnostic = next(json.loads(record.message) for record in caplog.records
                          if '"event": "job_write_skipped_superseded"' in record.message)
        assert diagnostic["error_code"] == "internal_error"
        assert diagnostic["request_id"] == "sequence-request" and diagnostic["delivery_id"] == runner.delivery_id
    else:
        assert sequence == ["diagnostic", "mark", "delivery_committed", "terminal_fields"]
        assert job.status == "failed_permanent" and delivery.status == "failed"
        assert attempts[0].error_code == job.error_code == "internal_error"


def test_email_state_update_gets_one_persisted_retry_grant(runner, monkeypatch):
    runner.seed("send_email")

    def fail(**_kwargs):
        raise send_email_job._EmailDeliveryStateUpdateRetryableError("email_delivery_state_update_unavailable")

    monkeypatch.setattr(send_email_job, "begin_delivery_attempt", fail)
    for attempt_no in (1, 2):
        assert jobs.process_jobs_once(worker_id="sequence")
        job, _, delivery, attempts = runner.read()
        assert job.max_attempts == 2 and job.request_payload["_delivery_state_retry_granted"] is True
        assert job.attempt_count == attempt_no and attempts[-1].status == "failed"
        assert job.error_code == "email_retryable" and delivery.status == "queued"
        assert job.status == ("retrying" if attempt_no == 1 else "failed_permanent")
        if attempt_no == 1:
            assert job.result_payload is None and job.next_attempt_at is not None
            with runner.owner.begin() as conn:
                conn.execute(text("UPDATE job_runs SET next_attempt_at = :now WHERE id = :id"),
                             {"now": datetime.now(timezone.utc) - timedelta(seconds=1), "id": runner.job_id})
