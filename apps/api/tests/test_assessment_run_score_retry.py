from __future__ import annotations

from datetime import datetime, timedelta, timezone
from submission_fixtures import persist_assessment_score_job
from uuid import UUID, uuid4

from sqlalchemy import event
from sqlalchemy.engine import Engine

from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.services.org_directory import ensure_organization
from app.repositories.runtime import session_repository
from app.repositories.store import store
from helpers import create_frozen_session, enqueue_live_score_job_for_test


def _create_run_with_score_jobs(
    client,
    admin_headers,
    monkeypatch,
    *,
    statuses: tuple[str, ...],
) -> tuple[str, list[tuple[str, str]]]:
    seeded = create_frozen_session()
    run = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Failed score retry",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run.status_code == 201, run.text

    session_jobs: list[tuple[str, str]] = []
    for index, job_status in enumerate(statuses, start=1):
        participant = client.post(
            f"/v1/assessment-runs/{run.json()['id']}/participants",
            headers=admin_headers,
            json={
                "participant_label": f"Candidate {index}",
                "participant_email": f"candidate-{index}@example.test",
            },
        )
        assert participant.status_code == 201, participant.text
        launch = client.post(
            "/v1/assessment-launch",
            json={"token": participant.json()["start_url"].split("token=", 1)[1]},
        )
        assert launch.status_code == 201, launch.text
        session_id = UUID(launch.json()["session_id"])
        session = session_repository.get_session(session_id)
        assert session is not None
        session_repository.save_session(
            session.model_copy(
                update={
                    "status": "submitted",
                    "final_response": "Synthetic retained scoring input.",
                }
            )
        )
        job = enqueue_live_score_job_for_test(session_id)
        with SessionLocal() as db:
            row = db.get(JobRunModel, str(job.job_id))
            assert row is not None
            row.status = job_status
            if job_status == "failed_permanent":
                row.attempt_count = 2
                row.error_code = "evaluator_schema_invalid"
                row.error_detail = "sanitized evaluator failure"
                row.completed_at = datetime.now(timezone.utc)
                row.next_attempt_at = None
            db.commit()
        session_jobs.append((str(session_id), str(job.job_id)))
    return run.json()["id"], session_jobs


def test_dashboard_exposes_failed_score_job_id_only_for_permanent_failure(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run_id, session_jobs = _create_run_with_score_jobs(
        client,
        admin_headers,
        monkeypatch,
        statuses=("failed_permanent", "pending"),
    )

    response = client.get(f"/v1/assessment-runs/{run_id}", headers=admin_headers)

    assert response.status_code == 200, response.text
    participants_by_session = {
        item["session_id"]: item for item in response.json()["participants"]
    }
    assert participants_by_session[session_jobs[0][0]]["failed_score_job_id"] == session_jobs[0][1]
    assert participants_by_session[session_jobs[1][0]]["failed_score_job_id"] is None


def test_dashboard_keeps_recorded_score_job_fields_and_uses_latest_for_retry(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run_id, session_jobs = _create_run_with_score_jobs(
        client,
        admin_headers,
        monkeypatch,
        statuses=("failed_permanent",),
    )
    session_id, recorded_job_id = session_jobs[0]
    latest_job_id = uuid4()
    with SessionLocal() as db:
        recorded = db.get(JobRunModel, recorded_job_id)
        assert recorded is not None
        recorded.request_payload = {
            **recorded.request_payload,
            "request_id": "recorded-job-request",
        }
        db.add(
            JobRunModel(
                id=str(latest_job_id),
                tenant_id="tenant_a",
                created_by="test_live_scorer",
                job_type="score",
                target_type="session",
                target_id=session_id,
                status="failed_permanent",
                request_payload={"request_id": "latest-job-request"},
                result_payload=None,
                error_code="latest_failure",
                error_detail="sanitized latest failure",
                attempt_count=3,
                max_attempts=3,
                created_at=recorded.created_at + timedelta(seconds=1),
                updated_at=recorded.updated_at + timedelta(seconds=1),
                completed_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
    persist_assessment_score_job(
        UUID(session_id),
        tenant_id="tenant_a",
        score_job_id=recorded_job_id,
    )

    response = client.get(f"/v1/assessment-runs/{run_id}", headers=admin_headers)

    assert response.status_code == 200, response.text
    participant = response.json()["participants"][0]
    assert participant["score_job_id"] == recorded_job_id
    assert participant["last_error_code"] == "evaluator_schema_invalid"
    assert participant["last_error_detail"] == (
        "Scoring failed. Contact support with request ID: recorded-job-request."
    )
    assert participant["failed_score_job_id"] == str(latest_job_id)


def test_retry_failed_score_jobs_requeues_all_failures_and_is_idempotent(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run_id, session_jobs = _create_run_with_score_jobs(
        client,
        admin_headers,
        monkeypatch,
        statuses=("failed_permanent", "pending", "failed_permanent"),
    )

    first = client.post(
        f"/v1/assessment-runs/{run_id}/score-jobs/retry-failed",
        headers={**admin_headers, "X-Request-ID": "run-score-retry"},
    )

    assert first.status_code == 200, first.text
    assert first.json() == {
        "run_id": run_id,
        "requeued": [
            {"session_id": session_jobs[0][0], "job_id": session_jobs[0][1]},
            {"session_id": session_jobs[2][0], "job_id": session_jobs[2][1]},
        ],
        "remaining_failed": 0,
    }
    retry_audits = [
        item
        for item in store.audit_logs
        if item["action"] == "requeue"
        and item["resource_type"] == "assessment_run_score_jobs"
        and item["resource_id"] == run_id
    ]
    assert [item["metadata"] for item in retry_audits] == [
        {"requeued": 2, "remaining_failed": 0}
    ]
    with SessionLocal() as db:
        assert db.get(JobRunModel, session_jobs[0][1]).status == "pending"
        assert db.get(JobRunModel, session_jobs[1][1]).status == "pending"
        assert db.get(JobRunModel, session_jobs[2][1]).status == "pending"

    second = client.post(
        f"/v1/assessment-runs/{run_id}/score-jobs/retry-failed",
        headers=admin_headers,
    )

    assert second.status_code == 200, second.text
    assert second.json() == {
        "run_id": run_id,
        "requeued": [],
        "remaining_failed": 0,
    }
    retry_audits = [
        item
        for item in store.audit_logs
        if item["action"] == "requeue"
        and item["resource_type"] == "assessment_run_score_jobs"
        and item["resource_id"] == run_id
    ]
    assert [item["metadata"] for item in retry_audits] == [
        {"requeued": 2, "remaining_failed": 0},
        {"requeued": 0, "remaining_failed": 0},
    ]


def test_retry_failed_score_jobs_reads_the_latest_jobs_once(client, admin_headers, monkeypatch) -> None:
    run_id, _session_jobs = _create_run_with_score_jobs(
        client, admin_headers, monkeypatch, statuses=("pending", "pending", "pending"))
    reads: list[str] = []

    def record(_conn, _cursor, statement, _parameters, _context, _many):
        if statement.startswith("SELECT") and "FROM job_runs" in statement:
            reads.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        response = client.post(f"/v1/assessment-runs/{run_id}/score-jobs/retry-failed", headers=admin_headers)
    finally:
        event.remove(Engine, "before_cursor_execute", record)

    assert response.json() == {"run_id": run_id, "requeued": [], "remaining_failed": 0}
    assert len(reads) == 1


def test_retry_failed_score_jobs_skips_missing_input_and_is_idempotent(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run_id, session_jobs = _create_run_with_score_jobs(
        client,
        admin_headers,
        monkeypatch,
        statuses=("failed_permanent", "failed_permanent"),
    )
    poisoned_session = session_repository.get_session(UUID(session_jobs[1][0]))
    assert poisoned_session is not None
    session_repository.save_session(
        poisoned_session.model_copy(update={"final_response": None})
    )

    first = client.post(
        f"/v1/assessment-runs/{run_id}/score-jobs/retry-failed",
        headers=admin_headers,
    )

    assert first.status_code == 200, first.text
    assert first.json() == {
        "run_id": run_id,
        "requeued": [
            {"session_id": session_jobs[0][0], "job_id": session_jobs[0][1]}
        ],
        "remaining_failed": 1,
    }

    second = client.post(
        f"/v1/assessment-runs/{run_id}/score-jobs/retry-failed",
        headers=admin_headers,
    )

    assert second.status_code == 200, second.text
    assert second.json() == {
        "run_id": run_id,
        "requeued": [],
        "remaining_failed": 1,
    }


def test_retry_failed_score_jobs_refuses_closed_run(
    client,
    admin_headers,
) -> None:
    seeded = create_frozen_session()
    run = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Closed score retry",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run.status_code == 201, run.text
    closed = client.patch(
        f"/v1/assessment-runs/{run.json()['id']}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert closed.status_code == 200, closed.text

    response = client.post(
        f"/v1/assessment-runs/{run.json()['id']}/score-jobs/retry-failed",
        headers=admin_headers,
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "run_closed"


def test_retry_failed_score_jobs_hides_cross_tenant_run(
    client,
    admin_headers,
) -> None:
    seeded = create_frozen_session()
    run = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Tenant-owned score retry",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run.status_code == 201, run.text
    ensure_organization("tenant_b")
    token = provisioned_access_token(
        role="admin",
        user_id="tenant_b_admin",
        tenant_id="tenant_b",
    ).access_token

    response = client.post(
        f"/v1/assessment-runs/{run.json()['id']}/score-jobs/retry-failed",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "assessment run not found"
