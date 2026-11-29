"""Score job entry point."""

from __future__ import annotations

from typing import Any

from app.models.jobs import JobRunModel
from app.services.score_job_evaluation import evaluate_and_persist
from app.services.score_job_reports import complete_score_session
from app.services.score_job_setup import prepare_score_job


def _handle_score_session(job: JobRunModel) -> dict[str, Any]:
    inputs, attempt = prepare_score_job(job)
    if attempt.resumed_report is not None and inputs.session.status == "scored":
        return attempt.resumed_report.score_result.model_dump(mode="json", exclude={"adaptive_feedback_pair", "session_record"})

    score_result, materialization = evaluate_and_persist(job, inputs, attempt)
    return complete_score_session(job, inputs, attempt, score_result, materialization)
