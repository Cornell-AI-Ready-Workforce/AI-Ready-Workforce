from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from helpers import valid_publish_payload

from app.services.jobs import process_jobs_until_empty
from app.repositories.runtime import session_repository
from bound_family import publish_bound
from retired_rows import RETIRED, detail, freeze_retired_protocol, label


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _setup_slide_defense_session(client, admin_headers, reviewer_headers) -> str:
    case = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Slide Defense Submit Test",
            "scenario": "Analyze a data-quality issue and defend a slide readout.",
            "artifacts": [],
            "metrics": [],
            "simulator_block_ids": ["analysis_core", "slides_readout", "oral_defense"],
            "simulator_tool_ids": [
                "sql_workspace",
                "python_workspace",
                "dashboard_workspace",
                "slides_workspace",
                "oral_workspace",
                "copilot",
            ],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]
    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200

    gen = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": str(uuid4())},
        json={"mode": "fixture", "template_id": "tpl_assessment_quality"},
    )
    assert gen.status_code == 202
    task_family_id = _job_result(client, gen.json()["job_id"], admin_headers)["task_family"]["id"]

    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review.status_code == 200
    publish = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert publish.status_code == 200

    session = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {
                "raw_content_opt_in": False,
                "retention_ttl_days": 30,
            },
        },
    )
    assert session.status_code == 201
    policy = session.json()["policy"]
    assert policy["primary_deliverable_type"] == "slides"
    assert policy["async_oral_defense_required"] is True
    assert policy["oral_defense_required"] is False
    return session.json()["id"]


def _create_submitted_slide_deliverable(client, candidate_headers, session_id: str) -> str:
    deliverable = client.post(
        f"/v1/sessions/{session_id}/deliverables",
        headers=candidate_headers,
        json={
            "content_markdown": "# Slide 1\nDecision-first headline",
            "deliverable_type": "slides",
            "content_json": {
                "slides": [{"title": f"Slide {index}", "bullets": [f"Bullet {index}"]} for index in range(1, 6)]
            },
            "artifact_manifest": {"template_id": "assessment-quality-sample-template"},
        },
    )
    assert deliverable.status_code == 201
    deliverable_id = deliverable.json()["id"]

    submit_deliverable = client.post(
        f"/v1/sessions/{session_id}/deliverables/{deliverable_id}/submit",
        headers=candidate_headers,
    )
    assert submit_deliverable.status_code == 200
    return deliverable_id


def test_slide_readout_submit_requires_primary_deliverable(client, admin_headers, reviewer_headers, candidate_headers):
    session_id = _setup_slide_defense_session(client, admin_headers, reviewer_headers)

    missing_primary = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "A written summary should not replace the required slide submission."},
    )

    assert missing_primary.status_code == 409
    assert "primary deliverable" in missing_primary.json()["detail"].lower()


def test_slide_readout_submit_creates_async_defense_session(client, admin_headers, reviewer_headers, candidate_headers):
    session_id = _setup_slide_defense_session(client, admin_headers, reviewer_headers)
    deliverable_id = _create_submitted_slide_deliverable(client, candidate_headers, session_id)

    submit = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"primary_deliverable_id": deliverable_id},
    )

    assert submit.status_code == 200
    payload = submit.json()
    assert payload["status"] == "submitted"
    assert payload["policy"]["primary_deliverable_id"] == deliverable_id
    defense_session_id = payload["policy"].get("defense_session_id")
    assert isinstance(defense_session_id, str) and defense_session_id

    defense_session = session_repository.get_session(UUID(defense_session_id))
    assert defense_session is not None
    assert defense_session.candidate_id == "candidate_1"
    assert defense_session.policy.get("case_stage") == "defense"
    assert defense_session.policy.get("source_session_id") == session_id
    assert defense_session.policy.get("oral_defense_required") is True


def test_assessment_readiness_failure_precedes_defense_session_mutation(
    client,
    admin_headers,
    reviewer_headers,
    candidate_headers,
    monkeypatch,
) -> None:
    session_id = _setup_slide_defense_session(client, admin_headers, reviewer_headers)
    deliverable_id = _create_submitted_slide_deliverable(
        client,
        candidate_headers,
        session_id,
    )
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    session.policy = {**session.policy, "assessment_mode": "assessment"}
    session_repository.save_session(session)
    acknowledged = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={
            "events": [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {},
                }
            ]
        },
    )
    assert acknowledged.status_code == 202, acknowledged.text

    def reject_unready_worker(_tenant_id: str) -> None:
        raise HTTPException(status_code=409, detail="scoring worker not ready")

    monkeypatch.setattr(
        "app.api.v1.endpoints.sessions.require_candidate_scoring_worker_ready",
        reject_unready_worker,
    )

    submitted = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"primary_deliverable_id": deliverable_id},
    )

    assert submitted.status_code == 409, submitted.text
    persisted = session_repository.get_session(UUID(session_id))
    assert persisted is not None
    assert "defense_session_id" not in persisted.policy
    assert all(
        event["event_type"] != "defense_session_created"
        for event in session_repository.list_events(UUID(session_id))
    )


# Every stored kind, then a snapshot key that holds a JSON null (read as unset) and one that holds an empty string
# (a stored value, so the detail prints it).
@pytest.mark.parametrize(
    ("protocol", "json_null"),
    [*((protocol, False) for protocol in RETIRED), (None, True), ("", False)],
    ids=[*map(label, RETIRED), "json_null", "empty_string"],
)
def test_retired_source_session_creates_no_defense_session(
    client, admin_headers, reviewer_headers, candidate_headers, protocol, json_null
) -> None:
    session_id = _setup_slide_defense_session(client, admin_headers, reviewer_headers)
    deliverable_id = _create_submitted_slide_deliverable(client, candidate_headers, session_id)
    freeze_retired_protocol(session_id, protocol=protocol, json_null=json_null)
    sessions_before = len(session_repository.list_sessions("tenant_a"))

    submitted = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"primary_deliverable_id": deliverable_id},
    )

    assert submitted.status_code == 409, submitted.text
    assert submitted.json()["detail"] == detail(protocol, dump=True)
    persisted = session_repository.get_session(UUID(session_id))
    assert persisted is not None
    assert persisted.status != "submitted"
    assert "defense_session_id" not in persisted.policy
    assert len(session_repository.list_sessions("tenant_a")) == sessions_before
    assert all(
        event["event_type"] != "defense_session_created"
        for event in session_repository.list_events(UUID(session_id))
    )
