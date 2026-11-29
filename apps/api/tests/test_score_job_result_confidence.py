"""The staff result of a score job, and of each score-derived job, serves no model confidence (split from
test_async_jobs.py, a size-baseline file)."""

from uuid import UUID

import pytest

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.repositories.runtime import session_repository
from app.services import score_job
from confidence_scan import confidence_leaks, stored_confidences
from helpers import create_frozen_session, persist_scored_result, steps_score
from retired_rows import store_job
from test_evidence_loops import _create_scored_session
from test_score_results_columns import running_job
from test_scoring_export import _prepare_scored_session
from test_steps_score_job import steps as steps


def _live_job(steps):
    """A steps_v1 score job run to completion; the worker stores the handler's return value (jobs.py)."""
    job = running_job(session_repository.get_session(steps()["t1"]))
    result = score_job._handle_score_session(job)
    with SessionLocal.begin() as db:
        row = db.get(JobRunModel, job.id)
        row.status, row.result_payload, row.lease_owner, row.lease_expires_at = "completed", result, None, None
    assert result["confidence"] == 0.0
    return job.id


def _stored_nonzero(steps):
    """A stored result that holds a non-zero confidence at the top and nested, as job_runs.result may keep it."""
    session_id = create_frozen_session(status="scored").id
    run_id = persist_scored_result(session_id, steps_score(session_id)).score_run_id
    result = {"session_id": str(session_id), "overall_score": 0.7, "confidence": 0.82, "needs_human_review": False,
              "dimension_evidence": {"delegation": {"score": 0.8, "confidence": 0.6, "levelCertainty": 2}}}
    return store_job("score", session_id, request={"session_id": str(session_id)}, result=result, run_id=run_id)


@pytest.mark.parametrize("make_job", [_live_job, _stored_nonzero], ids=["live_job", "stored_nonzero"])
def test_score_job_result_serves_no_model_confidence_to_hiring_roles(make_job, steps, client, reviewer_headers):
    job_id = make_job(steps)
    response = client.get(f"/v1/jobs/{job_id}/result", headers=reviewer_headers)
    assert response.status_code == 200, response.text
    assert response.json()["result"]["overall_score"] is not None
    assert confidence_leaks(response.json()) == []
    # The stored row keeps its value: the operator candidate-data.zip exports job_runs as stored.
    with SessionLocal() as db:
        assert "confidence" in db.get(JobRunModel, str(job_id)).result_payload


def _post(route, body):
    """Submit the job through its route."""
    def submit(client, headers, session_id, job_type):
        submitted = client.post(route.format(sid=session_id), json=body(session_id),
                                headers={**headers, "Idempotency-Key": f"confidence-{job_type}"})
        assert submitted.status_code == 202, submitted.text
        return submitted.json()["job_id"]
    return submit


def _submit_job(client, headers, session_id, job_type):
    """Submit the job as the service does: no route submits a session digest refresh."""
    from app.core.security import UserContext
    from app.services.jobs import submit_job

    admin = UserContext(role="admin", user_id="admin_1", organization_id="tenant_a", org_slug="tenant-a")
    return str(submit_job(job_type=job_type, target_type="session", target_id=UUID(session_id), user=admin,
                          request_payload={"session_id": session_id}, idempotency_key=f"confidence-{job_type}").job_id)


# The other score-derived job types: the scored-session builder (the export needs its required metrics), the job
# submission, and a score-content check of its result.
SCORE_DERIVED_JOBS = {
    "export": (_prepare_scored_session, _post("/v1/exports", lambda sid: {"session_id": sid}),
               lambda result: result["json"]["score_result"]["overall_score"] is not None),
    "interpretation_generate": (_create_scored_session, _post("/v1/reports/{sid}/interpret",
                                                              lambda sid: {"focus_dimensions": ["Diligence"]}),
                                lambda result: result["breakdown"]["dimension_scores"]["diligence"] is not None),
    "fairness_smoke_run": (_create_scored_session, _post("/v1/fairness/smoke-runs",
                                                         lambda sid: {"scope": "target_session", "target_session_id": sid}),
                           lambda result: result["summary"]["group_metrics"]["overall"]["mean_score"] is not None),
    # A steps_v1 score holds no trigger codes, the digest's only score content.
    "session_digest_refresh": (_create_scored_session, _submit_job,
                               lambda result: result["facts_json"]["trigger_codes"] == []),
}


@pytest.mark.parametrize("job_type", SCORE_DERIVED_JOBS)
def test_score_derived_job_results_serve_no_model_confidence(job_type, client, admin_headers, reviewer_headers,
                                                             candidate_headers):
    from app.services.jobs import process_jobs_until_empty

    build_session, submit, carries_score = SCORE_DERIVED_JOBS[job_type]
    session_id = build_session(client, admin_headers, reviewer_headers, candidate_headers)
    job_id = submit(client, admin_headers, session_id, job_type)
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)
    assert response.status_code == 200 and response.json()["status"] == "completed", response.text
    assert stored_confidences(session_id) == [0.0]
    assert carries_score(response.json()["result"])
    assert confidence_leaks(response.json()) == []
