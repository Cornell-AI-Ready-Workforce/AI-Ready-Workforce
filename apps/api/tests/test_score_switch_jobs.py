"""Stored result jobs follow the serving run; retired score retries cannot displace it."""

import json
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import ScoreResultModel, ScoreRunModel
from app.models.jobs import JobAttemptModel, JobRunModel
from app.models.model_calls import LLMCallRecordModel
from app.models.sessions import SessionModel
from app.services import jobs
from app.services.platform_operator_exports import read_tenant_candidate_data
from helpers import create_frozen_session, persist_scored_result, steps_score
from retired_rows import job_payloads, store_job
from test_score_switch import imported_pair, rows_bytes, switch
from test_score_version_import import registered_tenant  # noqa: F401


@pytest.mark.parametrize("kind", ["export", "candidate_debrief_summary"])
def test_result_of_a_promoted_run_retires_after_reverse_and_serves_after_repromote(
    client, operator_headers, admin_headers, monkeypatch, kind,
):
    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    assert switch(client, operator_headers, chunk).status_code == 200
    with SessionLocal() as db:
        result = db.scalar(select(ScoreResultModel).join(ScoreRunModel,
            ScoreRunModel.id == ScoreResultModel.score_run_id).where(
                ScoreResultModel.session_id == str(first.id), ScoreRunModel.is_current))
        result_id = result.id
    request, payload = job_payloads(kind, first.id, result_id, "steps_v1")
    job_id = store_job(kind, first.id, request=request, result=payload)
    saved = rows_bytes("job_runs")
    route = f"/v1/jobs/{job_id}/result"
    assert client.get(route, headers=admin_headers).status_code == 200

    assert switch(client, operator_headers, chunk, reverse=True).status_code == 200
    response = client.get(route, headers=admin_headers)
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == "scoring_protocol_retired"
    exported = read_tenant_candidate_data("tenant_a")
    row = next(row for row in map(json.loads, exported["tables/job_runs.jsonl"].splitlines()) if row["id"] == job_id)
    assert row["result_payload"] is None and row["score_status"] == "scoring_protocol_retired"

    assert switch(client, operator_headers, chunk).status_code == 200
    response = client.get(route, headers=admin_headers)
    assert response.status_code == 200, response.text
    assert {key: response.json()["result"][key] for key in payload} == payload
    exported = read_tenant_candidate_data("tenant_a")
    row = next(row for row in map(json.loads, exported["tables/job_runs.jsonl"].splitlines()) if row["id"] == job_id)
    assert row["result_payload"] == payload and row["score_status"] is None
    assert rows_bytes("job_runs") == saved


def test_requeued_retired_score_job_fails_before_creating_a_run_and_keeps_the_promotion(
    client, operator_headers, reviewer_headers, monkeypatch,
):
    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    job_id = str(uuid4())
    with SessionLocal.begin() as db:
        session = db.get(SessionModel, str(first.id))
        session.final_response = "Retained scoring input."
        session.policy = {**session.policy, "raw_content_opt_in": True}
        db.add(JobRunModel(id=job_id, tenant_id="tenant_a", created_by="worker", job_type="score",
            target_type="session", target_id=str(first.id), request_payload={"session_id": str(first.id), "mode": "live"},
            status="failed_permanent", attempt_count=1, max_attempts=1, error_code="scoring_protocol_retired"))
    assert switch(client, operator_headers, chunk).status_code == 200
    before = rows_bytes("score_runs", "score_results", "reports", "employer_session_views", "score_promotions", "sessions")

    response = client.post(f"/v1/jobs/{job_id}/requeue", headers=reviewer_headers)
    assert response.status_code == 200 and response.json()["status"] == "pending", response.text
    assert jobs.process_jobs_once()
    response = client.get(f"/v1/jobs/{job_id}", headers=reviewer_headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "failed_permanent"
    assert response.json()["error_code"] == "validation_error"
    assert response.json()["error_detail"].startswith("scoring_protocol_retired:moves_v1;")
    assert rows_bytes(*before) == before
    with SessionLocal() as db:
        assert db.scalar(select(ScoreRunModel.id).where(ScoreRunModel.job_id == job_id)) is None
        assert db.scalar(select(LLMCallRecordModel.id).where(LLMCallRecordModel.job_id == job_id)) is None
        attempts = db.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == job_id)).all()
        assert [(row.attempt_no, row.status, row.error_code) for row in attempts] == [(2, "failed", "validation_error")]


def test_a_historical_live_export_keeps_its_existing_read_contract(client, admin_headers):
    session = create_frozen_session(status="scored")
    first = persist_scored_result(session.id, steps_score(session.id))
    persist_scored_result(session.id, steps_score(session.id))
    with SessionLocal() as db:
        run = db.get(ScoreRunModel, str(first.score_run_id))
        assert run.mode == "live" and not run.is_current
    request, payload = job_payloads("export", session.id, first.id, "steps_v1")
    job_id = store_job("export", session.id, request=request, result=payload)
    response = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()["result"] == payload
