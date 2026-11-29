"""A running score job serves no result before it completes."""

from __future__ import annotations

from helpers import create_frozen_session, enqueue_live_score_job_for_test

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.services import jobs as jobs_service


def test_running_score_job_result_with_stage_is_still_not_ready(client) -> None:
    session = create_frozen_session(status="submitted")
    score_job = enqueue_live_score_job_for_test(session.id)
    with SessionLocal() as db:
        row = db.get(JobRunModel, str(score_job.job_id))
        assert row is not None
        row.status = "running"
        row.attempt_count = 1
        row.result_payload = {"stage": "summarizing"}
        db.commit()

    result = jobs_service.get_job_result(score_job.job_id, "tenant_a")

    assert result is not None
    assert result.status == "running"
    assert result.result == {
        "error_code": "job_not_ready",
        "error_detail": "Job result not available yet",
        "last_error_code": None,
        "last_error_detail": None,
        "current_step": "evaluate_session",
    }
