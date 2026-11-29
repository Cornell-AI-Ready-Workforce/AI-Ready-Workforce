from helpers import (
    append_test_scoring_events,
    create_validated_case,
    valid_publish_payload,
)
from sqlalchemy import func, select

from app.db.session import SessionLocal
from app.models.instruments import CaseSpecModel
from app.models.events import EventLogModel
from app.models.entities import ScoreResultModel
from app.services.jobs import process_jobs_until_empty
from bound_family import publish_bound
from stored_steps import store_steps_score


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _bootstrap_submitted_session(client, admin_headers, reviewer_headers, candidate_headers):
    case_res = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Persistence Case",
            "scenario": "Investigate conversion drop",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "copilot"],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]

    gen_res = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "db-persist-gen-1"},
    )
    assert gen_res.status_code == 202
    task_family_id = _job_result(client, gen_res.json()["job_id"], admin_headers)["task_family"]["id"]

    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review.status_code == 200

    publish = publish_bound(client, task_family_id, headers=reviewer_headers, json=valid_publish_payload())
    assert publish.status_code == 200

    session_res = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={"task_family_id": task_family_id, "candidate_id": "candidate_1", "policy": {"raw_content_opt_in": False}},
    )
    assert session_res.status_code == 201
    session_id = session_res.json()["id"]

    append_test_scoring_events(
        session_id,
        [
            {"event_type": "sql_query_run", "payload": {}},
            {"event_type": "verification_step_completed", "payload": {}},
        ],
        producer="execution_runtime",
    )

    submit = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "summary"},
    )
    assert submit.status_code == 200
    return case_id, session_id


def test_case_create_persists_to_database(client, admin_headers):
    response = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "DB Persisted Case",
            "scenario": "Check persistence",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    assert response.status_code == 201
    case_id = response.json()["id"]

    with SessionLocal() as db:
        row = db.get(CaseSpecModel, case_id)
        assert row is not None
        assert row.tenant_id == "tenant_a"


def test_events_and_scores_persist_to_database(client, admin_headers, reviewer_headers, candidate_headers):
    _, session_id = _bootstrap_submitted_session(client, admin_headers, reviewer_headers, candidate_headers)

    store_steps_score(session_id)

    with SessionLocal() as db:
        event_count = db.scalar(
            select(func.count()).select_from(EventLogModel).where(EventLogModel.session_id == session_id)
        )
        assert event_count >= 2

        score_row = db.execute(
            select(ScoreResultModel).where(ScoreResultModel.session_id == session_id)
        ).scalars().first()
        assert score_row is not None
        assert score_row.confidence >= 0.0
