"""What each surface answers for a report committed without served feedback (B-R3; synthetic data only)."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.repositories.runtime import scoring_repository, session_repository
from app.services import assessment_runs, cohort_report, score_job, steps_scoring
import test_steps_score_job as base
from test_score_results_columns import running_job
from test_steps_score_job import PERSON, _served
from test_steps_score_job_attempts import _set_attempt

steps = base.steps  # The pair fixture of test_steps_score_job.


def _surfaces(run_id, sid):
    """The participant list, debrief, self-reflection and cohort answers for one session."""
    dashboard = assessment_runs.get_assessment_dashboard(run_id=run_id, tenant_id="tenant_a")
    participant = next(p for p in dashboard.participants if p.session_id == sid)
    who = dict(session_id=sid, tenant_id="tenant_a", candidate_id=PERSON)
    try:
        assessment_runs.get_assessment_debrief(**who)
        debrief = "served"
    except HTTPException as exc:
        debrief = f"{exc.status_code} {exc.detail}"
    try:
        reflection = assessment_runs.get_self_reflection_status(**who).score_state
    except HTTPException as exc:
        reflection = f"{exc.status_code} {exc.detail}"
    cohort = next(r for r in cohort_report.load_cohort_participant_rows("tenant_a") if r.session_id == str(sid))
    return {"participant_list": participant.status, "debrief": debrief, "self_reflection": reflection,
            "cohort": cohort.status}


def _score_jobs(sid):
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(JobRunModel).where(JobRunModel.target_id == str(sid)))


@pytest.mark.parametrize("job_state,reflection", [("failed", "failed"), ("active", "pending")])
def test_a_report_without_served_feedback(steps, monkeypatch, job_state, reflection):
    pair = steps()
    job = running_job(session_repository.get_session(pair["t1"]))

    def serve_fails(*_args, **_kwargs):
        raise OperationalError("INSERT", None, Exception("server closed the connection unexpectedly"))

    monkeypatch.setattr(steps_scoring, "serve_steps_feedback", serve_fails)
    with pytest.raises(OperationalError):
        score_job._handle_score_session(_set_attempt(job.id, job.max_attempts) if job_state == "failed" else job)
    if job_state == "failed":
        with SessionLocal.begin() as db:
            db.get(JobRunModel, job.id).status = "failed_permanent"  # The worker's terminal write on the last attempt.
    assert scoring_repository.get_report(pair["t1"]) is not None and _served(pair["t1"]) is None
    jobs_before = _score_jobs(pair["t1"])
    # Staff surfaces answer from "score available", candidate surfaces from "feedback published" (Pick 1 = A).
    # When self-reflection checked score availability, it answered "ready" in both job states.
    assert _surfaces(pair["run"], pair["t1"]) == {
        "participant_list": "scored",
        "debrief": "409 Assessment feedback is not ready yet.",
        "self_reflection": reflection,
        "cohort": "scored",
    }
    # No read repairs the state (the repair is not built in this part).
    assert _score_jobs(pair["t1"]) == jobs_before
    assert session_repository.get_session(pair["t1"]).status == "submitted"
