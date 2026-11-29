from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import logging
from uuid import uuid4

import pytest
from psycopg.errors import QueryCanceled
from sqlalchemy import select

from app.core.config import get_settings
from app.core.principal_context import with_principal
from app.db.session import SessionLocal
from app.models.jobs import JobAttemptModel, JobRunModel
from app.models.entities import ScoreRunModel
from app.models.sessions import SessionModel
from app.services import jobs as jobs_service
from app.services import send_email_job
from app.repositories.runtime import session_repository
from app.services.job_dispatch import worker_principal_for_tenant
from app.services.org_directory import ensure_organization
from app.services.score_run import RubricProvenance, record_score_run
from helpers import create_frozen_session, enqueue_live_score_job_for_test
from requeue_score_history import failed_steps_score_runs
import test_steps_score_job

# Requeued score jobs run on a steps_v1 session; the retired scorers refuse new scores.
steps = test_steps_score_job.steps


def _steps_session(steps):
    """A submitted steps_v1 Task 1 with the retained scoring input that requeue checks."""
    session_id = steps()["t1"]
    with SessionLocal() as db:
        db.get(SessionModel, str(session_id)).final_response = "Retained scoring input."
        db.commit()
    return session_id


@pytest.mark.parametrize("prior_attempts,job_type,retry_budget,base_seconds,error,delays", [
    (0, "score", 4, 2.0, RuntimeError("retry probe"), (2, 4, 8)),
    (12, "score", 4, 2.0, RuntimeError("retry probe"), (2, 4, 8)),
    (12, "score", 4, 2.0, QueryCanceled("retry probe"), (30, 60, 120)),
    (0, "score", 4, 45.0, QueryCanceled("retry probe"), (45, 90, 180)),
    (12, "annotate_segments", 3, 2.0, RuntimeError("retry probe"), (2, 4, 8)),
])
def test_retry_delays_use_the_current_attempt_window(
    client, reviewer_headers, monkeypatch, prior_attempts, job_type, retry_budget,
    base_seconds, error, delays,
):
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_max_attempts_default", 4)
    monkeypatch.setattr(settings, "worker_retry_base_seconds", base_seconds)
    job_id = str(uuid4())
    with SessionLocal() as db:
        db.add(JobRunModel(
            id=job_id, tenant_id="tenant_a", created_by="tester", job_type=job_type,
            target_type="session", target_id=str(uuid4()), request_payload={},
            status="failed_permanent" if prior_attempts else "pending",
            attempt_count=prior_attempts, max_attempts=retry_budget,
        ))
        db.commit()
    if prior_attempts:
        response = client.post(f"/v1/jobs/{job_id}/requeue", headers=reviewer_headers)
        assert response.status_code == 200, response.text
        assert response.json()["max_attempts"] == prior_attempts + retry_budget

    def fail(_job):
        raise error

    monkeypatch.setitem(jobs_service.JOB_TYPES, job_type, replace(jobs_service.JOB_TYPES[job_type], run=fail))
    for attempt_no, delay in enumerate(delays[:retry_budget - 1], start=1):
        assert jobs_service.process_jobs_once()
        with SessionLocal() as db:
            job = db.get(JobRunModel, job_id)
            assert job.status == "retrying"
            assert job.attempt_count == prior_attempts + attempt_no
            assert job.next_attempt_at - job.updated_at == timedelta(seconds=delay)
            job.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()


def test_email_state_retry_grant_preserves_backoff(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_max_attempts_default", 3)
    monkeypatch.setattr(settings, "worker_retry_base_seconds", 2.0)
    job_id = str(uuid4())
    with SessionLocal() as db:
        db.add(JobRunModel(
            id=job_id, tenant_id="tenant_a", created_by="tester", job_type="send_email",
            target_type="email_delivery", target_id=str(uuid4()), request_payload={},
            status="pending", attempt_count=0, max_attempts=3,
        ))
        db.commit()

    def fail(_job):
        raise send_email_job._EmailDeliveryStateUpdateRetryableError()

    monkeypatch.setitem(jobs_service.JOB_TYPES, "send_email", replace(jobs_service.JOB_TYPES["send_email"], run=fail))
    delays = []
    for attempt_no in range(1, 4):
        assert jobs_service.process_jobs_once()
        with SessionLocal() as db:
            job = db.get(JobRunModel, job_id)
            assert job.status == "retrying"
            assert job.attempt_count == attempt_no
            delays.append((job.next_attempt_at - job.updated_at).total_seconds())
            job.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
    assert delays == [2.0, 4.0, 8.0]


def test_shutdown_refund_does_not_grow_the_next_retry_delay(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_max_attempts_default", 3)
    monkeypatch.setattr(settings, "worker_retry_base_seconds", 2.0)
    job_id = str(uuid4())
    with SessionLocal() as db:
        db.add(JobRunModel(
            id=job_id, tenant_id="tenant_a", created_by="tester", job_type="score",
            target_type="session", target_id=str(uuid4()), request_payload={},
            status="pending", attempt_count=0, max_attempts=3,
        ))
        db.commit()

    with with_principal(worker_principal_for_tenant("tenant_a")):
        assert jobs_service._claim_next_job(
            worker_id="stopped-worker", now=datetime.now(timezone.utc),
        ) is not None
    assert jobs_service.release_worker_jobs(tenant_id="tenant_a", worker_id="stopped-worker") == 1

    def fail(_job):
        raise RuntimeError("retry probe")

    monkeypatch.setitem(jobs_service.JOB_TYPES, "score", replace(jobs_service.JOB_TYPES["score"], run=fail))
    assert jobs_service.process_jobs_once()
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job.status == "retrying"
        assert job.attempt_count == 2
        assert job.max_attempts == 4
        assert job.next_attempt_at - job.updated_at == timedelta(seconds=2)
        attempts = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == job_id)
                              .order_by(JobAttemptModel.attempt_no)).all()
        assert [(attempt.attempt_no, attempt.status) for attempt in attempts] == [
            (1, "interrupted"), (2, "failed"),
        ]


def test_staff_can_requeue_permanently_failed_score_job_with_fresh_retry_budget(
    client,
    reviewer_headers,
    monkeypatch,
    steps,
) -> None:
    monkeypatch.setattr(get_settings(), "worker_max_attempts_default", 4)
    score_job = enqueue_live_score_job_for_test(_steps_session(steps))
    completed_at = datetime.now(timezone.utc)
    with SessionLocal() as db:
        row = db.get(JobRunModel, str(score_job.job_id))
        assert row is not None
        row.status = "failed_permanent"
        row.attempt_count = 1
        row.max_attempts = 9
        row.error_code = "evaluator_schema_invalid"
        row.error_detail = "llm_parse_failure"
        row.completed_at = completed_at
        row.next_attempt_at = None
        row.updated_at = completed_at
        db.commit()

    response = client.post(
        f"/v1/jobs/{score_job.job_id}/requeue",
        headers={**reviewer_headers, "X-Request-ID": "job-requeue-happy"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["job_id"] == str(score_job.job_id)
    assert payload["status"] == "pending"
    assert payload["attempt_count"] == 1
    assert payload["max_attempts"] == 5
    assert payload["error_code"] is None
    assert payload["error_detail"] is None
    assert payload["last_error_code"] is None
    assert payload["last_error_detail"] is None
    assert payload["completed_at"] is None
    assert payload["next_attempt_at"] is not None

    with SessionLocal() as db:
        reset_row = db.get(JobRunModel, str(score_job.job_id))
        assert reset_row is not None
        assert reset_row.status == "pending"
        assert reset_row.attempt_count == 1
        assert reset_row.max_attempts == 5
        assert reset_row.error_code is None
        assert reset_row.error_detail is None
        assert reset_row.completed_at is None
        assert reset_row.next_attempt_at is not None
        assert reset_row.updated_at >= completed_at

    assert jobs_service.process_jobs_until_empty() >= 1
    completed = client.get(
        f"/v1/jobs/{score_job.job_id}",
        headers=reviewer_headers,
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"


@pytest.mark.parametrize(("attempt_count", "score_attempts", "job_attempts", "attempt_floor"), [
    pytest.param(3, (1, 2, 3), (), 3, id="preserved-counter"),
    pytest.param(3, (4,), (), 4, id="score-run-ahead"),
    pytest.param(3, (), (4,), 4, id="job-attempt-ahead"),
    pytest.param(3, (4,), (6,), 6, id="both-histories-ahead"),
    pytest.param(5, (3,), (4,), 5, id="counter-ahead"),
])
def test_requeued_score_job_appends_a_new_attempt_after_existing_score_runs(
    client, reviewer_headers, steps, attempt_count, score_attempts, job_attempts, attempt_floor,
):
    session = session_repository.get_session(_steps_session(steps))
    score_job = enqueue_live_score_job_for_test(session.id)
    with SessionLocal() as db:
        job = db.get(JobRunModel, str(score_job.job_id))
        job.status = "failed_permanent"
        job.attempt_count = attempt_count
        job.max_attempts = 3
        job.completed_at = datetime.now(timezone.utc)
        for attempt in job_attempts:
            db.add(JobAttemptModel(
                id=str(uuid4()), tenant_id="tenant_a", job_id=job.id,
                attempt_no=attempt, status="failed", completed_at=job.completed_at,
            ))
        db.commit()
        idempotency = (job.idempotency_scope, job.idempotency_key)
    prior_runs = failed_steps_score_runs(str(session.id), str(score_job.job_id), score_attempts)

    response = client.post(f"/v1/jobs/{score_job.job_id}/requeue", headers=reviewer_headers)
    assert response.status_code == 200, response.text
    assert response.json()["attempt_count"] == attempt_floor
    assert response.json()["max_attempts"] == attempt_floor + 3
    assert jobs_service.process_jobs_once()
    with SessionLocal() as db:
        job = db.get(JobRunModel, str(score_job.job_id))
        assert job.status == "completed", (job.error_code, job.error_detail)
        assert job.attempt_count == attempt_floor + 1
        assert job.max_attempts == attempt_floor + 3
        assert (job.idempotency_scope, job.idempotency_key) == idempotency
        runs = db.scalars(select(ScoreRunModel).where(ScoreRunModel.job_id == job.id)
                          .order_by(ScoreRunModel.job_attempt)).all()
        assert [run.id for run in runs[:-1]] == [run["id"] for run in prior_runs]
        assert [(run.job_attempt, run.status, run.is_current) for run in runs] == [
            *[(attempt, "failed", False) for attempt in score_attempts],
            (attempt_floor + 1, "completed", True),
        ]
        attempts = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == job.id)
                              .order_by(JobAttemptModel.attempt_no)).all()
        assert [(attempt.attempt_no, attempt.status) for attempt in attempts] == [
            *[(attempt, "failed") for attempt in job_attempts],
            (attempt_floor + 1, "completed"),
        ]


@pytest.mark.parametrize("history_tenant", ["tenant_a", "tenant_b"])
def test_requeue_ignores_other_jobs_attempt_history(client, reviewer_headers, history_tenant):
    ensure_organization(history_tenant)
    session = create_frozen_session(
        status="submitted", final_response="Retained scoring input.", policy={"raw_content_opt_in": True},
    )
    score_job = enqueue_live_score_job_for_test(session.id)
    other_session = create_frozen_session(tenant_id=history_tenant, status="submitted")
    other_job = enqueue_live_score_job_for_test(other_session.id, tenant_id=history_tenant)
    with SessionLocal() as db:
        job = db.get(JobRunModel, str(score_job.job_id))
        job.status = "failed_permanent"
        job.attempt_count = 3
        db.add(JobAttemptModel(
            id=str(uuid4()), tenant_id=history_tenant, job_id=str(other_job.job_id),
            attempt_no=100, status="failed",
        ))
        db.commit()
    record_score_run(
        tenant_id=history_tenant, session_id=str(other_session.id), scorer_version="test",
        rubric=RubricProvenance("r1", "1.0", None), status="failed", is_current=False,
        job_id=str(other_job.job_id), job_attempt=101,
    )

    response = client.post(f"/v1/jobs/{score_job.job_id}/requeue", headers=reviewer_headers)

    assert response.status_code == 200, response.text
    assert response.json()["attempt_count"] == 3
    assert response.json()["max_attempts"] == 6
    with SessionLocal() as db:
        unchanged = db.get(JobRunModel, str(other_job.job_id))
        assert unchanged.status == "pending"
        assert unchanged.attempt_count == 0


def test_requeue_matches_real_annotation_enqueue_budget(client, reviewer_headers, monkeypatch):
    from app.services.session_segments import enqueue_session_segments

    monkeypatch.setattr(get_settings(), "worker_max_attempts_default", 4)
    session = create_frozen_session(status="submitted")
    enqueue_session_segments(session.id, tenant_id="tenant_a")
    with SessionLocal() as db:
        job = db.scalars(select(JobRunModel).where(
            JobRunModel.job_type == "annotate_segments", JobRunModel.target_id == str(session.id),
        )).one()
        job_id = job.id
        retry_budget = job.max_attempts
        assert retry_budget == 3
        job.status = "failed_permanent"
        job.attempt_count = 5
        job.max_attempts = 12
        db.commit()

    response = client.post(f"/v1/jobs/{job_id}/requeue", headers=reviewer_headers)
    assert response.status_code == 200, response.text
    assert response.json()["attempt_count"] == 5
    assert response.json()["max_attempts"] == 5 + retry_budget


@pytest.mark.parametrize("job_status", ["pending", "running", "completed"])
def test_requeue_refuses_job_that_is_not_permanently_failed(
    client,
    reviewer_headers,
    job_status,
) -> None:
    session = create_frozen_session(
        status="submitted",
        final_response="Retained scoring input.",
        policy={"raw_content_opt_in": True},
    )
    score_job = enqueue_live_score_job_for_test(session.id)
    with SessionLocal() as db:
        row = db.get(JobRunModel, str(score_job.job_id))
        assert row is not None
        row.status = job_status
        db.commit()

    response = client.post(
        f"/v1/jobs/{score_job.job_id}/requeue",
        headers=reviewer_headers,
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "job_not_failed_permanent"
    assert response.json()["error_code"] == "job_not_failed_permanent"


def test_requeue_refuses_score_job_when_scoring_input_is_unavailable(
    client,
    reviewer_headers,
) -> None:
    session = create_frozen_session(
        status="submitted",
        final_response=None,
        policy={"raw_content_opt_in": False},
    )
    score_job = enqueue_live_score_job_for_test(session.id)
    with SessionLocal() as db:
        row = db.get(JobRunModel, str(score_job.job_id))
        assert row is not None
        row.status = "failed_permanent"
        row.attempt_count = 1
        row.error_code = "evaluator_schema_invalid"
        row.error_detail = "llm_parse_failure"
        row.completed_at = datetime.now(timezone.utc)
        db.commit()

    response = client.post(
        f"/v1/jobs/{score_job.job_id}/requeue",
        headers=reviewer_headers,
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "scoring_input_unavailable"
    assert response.json()["error_code"] == "scoring_input_unavailable"
    with SessionLocal() as db:
        unchanged = db.get(JobRunModel, str(score_job.job_id))
        assert unchanged is not None
        assert unchanged.status == "failed_permanent"
        assert unchanged.attempt_count == 1


def test_requeue_hides_job_owned_by_another_tenant(
    client,
    reviewer_headers,
) -> None:
    foreign_job_id = uuid4()
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add(
            JobRunModel(
                id=str(foreign_job_id),
                tenant_id="tenant_b",
                created_by="tenant_b_staff",
                job_type="export",
                target_type="session",
                target_id=str(uuid4()),
                status="failed_permanent",
                request_payload={},
                result_payload=None,
                error_code="validation_error",
                error_detail="sanitized failure",
                attempt_count=1,
                max_attempts=3,
                created_at=now,
                updated_at=now,
                completed_at=now,
            )
        )
        db.commit()

    response = client.post(
        f"/v1/jobs/{foreign_job_id}/requeue",
        headers=reviewer_headers,
    )

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Job not found"
    with SessionLocal() as db:
        foreign_row = db.get(JobRunModel, str(foreign_job_id))
        assert foreign_row is not None
        assert foreign_row.status == "failed_permanent"


def test_requeue_emits_structured_audit_event_with_request_id(
    client,
    reviewer_headers,
    caplog,
) -> None:
    session = create_frozen_session(
        status="submitted",
        final_response="Retained scoring input.",
        policy={"raw_content_opt_in": True},
    )
    score_job = enqueue_live_score_job_for_test(session.id)
    with SessionLocal() as db:
        row = db.get(JobRunModel, str(score_job.job_id))
        assert row is not None
        row.status = "failed_permanent"
        row.attempt_count = 1
        row.error_code = "evaluator_schema_invalid"
        row.error_detail = "llm_parse_failure"
        row.completed_at = datetime.now(timezone.utc)
        db.add(JobAttemptModel(
            id=str(uuid4()), tenant_id="tenant_a", job_id=row.id,
            attempt_no=4, status="failed", completed_at=row.completed_at,
        ))
        db.commit()

    jobs_logger = logging.getLogger("aiw.jobs")
    previous_disabled = jobs_logger.disabled
    jobs_logger.disabled = False
    try:
        with caplog.at_level(logging.INFO, logger="aiw.jobs"):
            response = client.post(
                f"/v1/jobs/{score_job.job_id}/requeue",
                headers={
                    **reviewer_headers,
                    "X-Request-ID": "job-requeue-audit",
                },
            )
    finally:
        jobs_logger.disabled = previous_disabled

    assert response.status_code == 200, response.text
    events = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "aiw.jobs"
    ]
    assert {
        "event": "job_requeued",
        "request_id": "job-requeue-audit",
        "job_id": str(score_job.job_id),
        "tenant_id": "tenant_a",
        "job_type": "score",
        "status": "pending",
        "attempt_count": 4,
        "max_attempts": 7,
        "error_code": None,
        "error_detail": None,
        "latency_ms": None,
    } in events


def test_job_events_omit_score_detail_and_sanitize_other_details(caplog) -> None:
    jobs_logger = logging.getLogger("aiw.jobs")
    previous_disabled = jobs_logger.disabled
    jobs_logger.disabled = False
    try:
        with caplog.at_level(logging.INFO, logger="aiw.jobs"):
            jobs_service._log_job_event(
                event="job_failed",
                job_id="score-job",
                tenant_id="tenant_a",
                job_type="score",
                status="failed_permanent",
                error_code="evaluator_schema_invalid",
                error_detail="Candidate candidate@example.test wrote private material.",
            )
            jobs_service._log_job_event(
                event="job_failed",
                job_id="email-job",
                tenant_id="tenant_a",
                job_type="send_email",
                status="failed_permanent",
                error_code="email_permanent",
                error_detail="candidate@example.test provider rejection",
            )
            jobs_service._log_job_event(
                event="job_failed",
                job_id="chat-job",
                tenant_id="tenant_a",
                job_type="feedback_chat_reply",
                status="failed_permanent",
                error_code="provider_error",
                error_detail="reply text quoting the candidate",
            )
            jobs_service._log_job_event(
                event="job_failed",
                job_id="export-job",
                tenant_id="tenant_a",
                job_type="export",
                status="failed_permanent",
                error_code="export_failed",
                error_detail="x" * 250,
            )
    finally:
        jobs_logger.disabled = previous_disabled

    events = {
        payload["job_id"]: payload
        for record in caplog.records
        if record.name == "aiw.jobs"
        for payload in [json.loads(record.getMessage())]
    }
    assert events["score-job"]["error_code"] == "evaluator_schema_invalid"
    assert events["score-job"]["error_detail"] is None
    assert events["chat-job"]["error_detail"] is None
    assert "candidate@example.test" not in events["email-job"]["error_detail"]
    assert len(events["email-job"]["error_detail"]) <= 200
    assert events["export-job"]["error_detail"] == "x" * 200


def test_candidate_cannot_requeue_jobs(client, candidate_headers) -> None:
    response = client.post(
        f"/v1/jobs/{uuid4()}/requeue",
        headers=candidate_headers,
    )
    assert response.status_code == 403, response.text
