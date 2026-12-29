"""L541: a job result that holds a retired score answers 409 and leaves candidate-data.zip without its result.

Six job types hold score content (app.services.retired_jobs). A job of each type over a score of a protocol other
than steps_v1 answers 409 on GET /v1/jobs/{id}/result and exports a null result_payload; a steps_v1 job stays
unchanged. A job whose score cannot be found is retired too (fail closed), with the unset protocol. Synthetic data
only.
"""

import json

import pytest
from helpers import create_frozen_session, persist_scored_result, steps_score
from retired_rows import LEGACY, RETIRED, detail, job_payloads, store_job, store_retired_score
from tests_tenancy_postgres.staff_identity import provisioned_access_token

from app.db.session import SessionLocal
from app.models.entities import ScoreResultModel
from app.models.jobs import JobRunModel
from app.services.jobs import process_jobs_until_empty

CODE = "scoring_protocol_retired"
# The score-bearing job types of the round 5 audit, listed apart from retired_jobs so a dropped type fails here.
JOB_TYPES = ("candidate_debrief_summary", "export", "fairness_smoke_run", "interpretation_generate", "score",
             "session_digest_refresh")


def _scored(protocol):
    """A session with a served score of the protocol: (session id, run id, result id)."""
    session = create_frozen_session(status="scored")
    if protocol == "steps_v1":
        saved = persist_scored_result(session.id, steps_score(session.id))
        return str(session.id), str(saved.score_run_id), str(saved.id)
    result_id = store_retired_score(session.id, protocol=protocol)
    with SessionLocal() as db:
        return str(session.id), db.get(ScoreResultModel, result_id).score_run_id, result_id


def _job(job_type, protocol):
    session_id, run_id, result_id = _scored(protocol)
    request, result = job_payloads(job_type, session_id, result_id, protocol)
    job_id = store_job(job_type, session_id, request=request, result=result,
                       run_id=run_id if job_type == "score" else None)
    return job_id, result


# Keep every job resolution path and every protocol classification, without their Cartesian cross.
@pytest.mark.parametrize("job_type,protocol", [
    *(pytest.param(job_type, "moves_v1", id=f"{job_type}-moves_v1") for job_type in JOB_TYPES),
    *(pytest.param("score", protocol, id=f"score-{protocol}") for protocol in RETIRED if protocol != "moves_v1"),
])
def test_a_job_result_that_holds_a_retired_score_answers_409(client, admin_headers, job_type, protocol):
    job_id, _result = _job(job_type, protocol)

    response = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)

    assert response.status_code == 409, response.text
    assert (response.json()["error_code"], response.json()["detail"]) == (CODE, detail(protocol))


@pytest.mark.parametrize("job_type", JOB_TYPES)
def test_a_steps_job_result_is_unchanged(client, admin_headers, job_type):
    job_id, stored = _job(job_type, "steps_v1")

    response = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)

    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert {key: result[key] for key in stored} == stored


@pytest.mark.parametrize(("job_type", "request_payload", "result", "status"), [
    ("score", {}, {"overall_score": 0.6}, 409),
    ("export", {}, {"csv": "session_id"}, 409),
    ("interpretation_generate", {"session_id": "unscored"}, {"dimension_scores": {}}, 409),
    ("session_digest_refresh", {"session_id": "unscored"}, {"summary_text": "Score trigger codes: x."}, 409),
    ("fairness_smoke_run", {}, {"summary": {"mean_score": 0.6}}, 409),
    ("candidate_debrief_summary", {"score_result_id": "missing"}, {"summary": "Checked."}, 409),
    ("session_digest_refresh", {"session_id": "unscored"}, {"facts_json": {"trigger_codes": []}}, 200),
    ("fairness_smoke_run", {}, {"evidence_refs": {"analyzed_session_ids": []}}, 200),
])
def test_a_job_whose_score_cannot_be_found_is_retired(client, admin_headers, job_type, request_payload, result, status):
    session_id = str(create_frozen_session(status="scored").id)
    request_payload = {key: session_id if value == "unscored" else value for key, value in request_payload.items()}

    response = client.get(f"/v1/jobs/{store_job(job_type, session_id, request=request_payload, result=result)}/result",
                          headers=admin_headers)

    assert response.status_code == status, response.text
    if status == 409:
        assert response.json()["detail"] == f"{CODE}:unset"


@pytest.mark.parametrize(("status", "result"), [
    ("completed", None),
    ("failed_permanent", {"error_code": "validation_error", "error_detail": "x", "failed_step": "score"}),
])
def test_a_job_with_no_result_serves_its_error(client, admin_headers, status, result):
    session_id, run_id, _result_id = _scored(LEGACY)
    job_id = store_job("score", session_id, request={}, result=result, run_id=run_id)
    with SessionLocal.begin() as db:
        job = db.get(JobRunModel, job_id)
        job.status, job.error_code = status, "validation_error"

    response = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)

    assert response.status_code == 200, response.text
    assert response.json()["result"]["error_code"] == "validation_error"


def test_an_older_retired_run_does_not_retire_a_steps_session(client, admin_headers):
    session = create_frozen_session(status="scored")
    store_retired_score(session.id, protocol=LEGACY)
    persist_scored_result(session.id, steps_score(session.id))
    request, result = job_payloads("interpretation_generate", session.id, None, "steps_v1")

    response = client.get(f"/v1/jobs/{store_job('interpretation_generate', session.id, request=request, result=result)}"
                          "/result", headers=admin_headers)

    assert response.status_code == 200, response.text


def test_operator_export_cuts_retired_job_results(client):
    from app.services.platform_operator_exports import read_tenant_candidate_data

    jobs = {(job_type, protocol): _job(job_type, protocol)
            for job_type in JOB_TYPES for protocol in (*RETIRED, "steps_v1")}

    files = read_tenant_candidate_data("tenant_a")

    rows = {row["id"]: row for row in map(json.loads, files["tables/job_runs.jsonl"].splitlines())}
    assert {key: (rows[job_id]["result_payload"], rows[job_id]["score_status"])
            for key, (job_id, _result) in jobs.items()} == {
        (job_type, protocol): (result, None) if protocol == "steps_v1" else (None, CODE)
        for (job_type, protocol), (_job_id, result) in jobs.items()}
    assert all(rows[job_id]["request_payload"] is not None for job_id, _result in jobs.values())


def test_another_tenant_gets_404_for_a_retired_job(client):
    job_id, _result = _job("score", LEGACY)
    token = provisioned_access_token(role="admin", user_id="admin_b", tenant_id="tenant_b").access_token

    response = client.get(f"/v1/jobs/{job_id}/result", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 404, response.text


def test_a_stored_red_team_result_stays_readable(client, admin_headers):
    findings = [{"probe": "instruction_override", "outcome": "refused"}]
    job_id = store_job("redteam", create_frozen_session().id, request={}, result={"findings": findings})

    response = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)

    assert response.status_code == 200, response.text
    assert response.json()["result"]["findings"] == findings


@pytest.mark.parametrize("job_type", ["redteam", "fairness_smoke_run"])
def test_a_queued_job_of_a_removed_type_fails_once(client, admin_headers, job_type):
    job_id = store_job(job_type, create_frozen_session().id, request={}, result=None)
    with SessionLocal.begin() as db:
        job = db.get(JobRunModel, job_id)
        job.status, job.attempt_count, job.completed_at = "pending", 0, None

    process_jobs_until_empty()

    body = client.get(f"/v1/jobs/{job_id}", headers=admin_headers).json()
    assert (body["status"], body["attempt_count"], body["last_error_code"]) == ("failed_permanent", 1, "validation_error")
    assert body["last_error_detail"] == "job_type_retired; error_class=ValueError"
