"""WS10 A2 — content-capture events carry references, never raw bodies."""

from __future__ import annotations

from uuid import uuid4

from helpers import create_validated_case
from helpers import valid_publish_payload

from app.events import content_reference
from app.services.jobs import process_jobs_until_empty
from app.repositories.runtime import session_repository
from bound_family import publish_bound


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _setup_session(client, admin_headers, *, raw_content_opt_in: bool = True) -> str:
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "A2 Capture",
            "scenario": "Test scenario",
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    assert case.status_code == 201
    gen = client.post(
        f"/v1/cases/{case.json()['id']}/generate",
        headers={**admin_headers, "Idempotency-Key": str(uuid4())},
    )
    assert gen.status_code == 202
    family_id = _job_result(client, gen.json()["job_id"], admin_headers)["task_family"]["id"]
    assert client.post(
        f"/v1/task-families/{family_id}/review",
        headers=admin_headers,
        json={"decision": "approve", "review_note": "ready"},
    ).status_code == 200
    assert publish_bound(
        client, family_id,
        headers=admin_headers,
        json=valid_publish_payload(),
    ).status_code == 200
    session = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": raw_content_opt_in},
        },
    )
    assert session.status_code == 201
    return session.json()["id"]


# --- Reference helper (pure) -----------------------------------------------


def test_content_reference_carries_location_and_length_not_body() -> None:
    ref = content_reference(store="sessions", key="s1", field="final_response", body="secret memo")
    assert ref == {
        "store": "sessions",
        "key": "s1",
        "field": "final_response",
        "content_length": len("secret memo"),
    }
    assert "secret memo" not in str(ref)  # the raw body is never embedded


# --- final_response_captured (integration) ---------------------------------


def test_submit_emits_final_response_captured_reference(client, admin_headers, candidate_headers) -> None:
    session_id = _setup_session(client, admin_headers)
    memo = "Final memo body captured by reference for A2."
    submit = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": memo},
    )
    assert submit.status_code == 200

    events = session_repository.list_events(session_id)
    captured = [e for e in events if e["event_type"] == "final_response_captured"]
    assert len(captured) == 1
    payload = captured[0]["payload"]
    assert payload["store"] == "sessions"
    assert payload["field"] == "final_response"
    assert payload["key"] == str(session_id)
    assert "content_hash" not in payload
    assert payload["content_length"] == len(memo)
    assert memo not in str(payload)  # reference only, never the raw body
    assert captured[0]["actor"] == "system"


# --- deliverable_submitted enrichment (integration) ------------------------


def test_deliverable_submitted_carries_reference(client, admin_headers, candidate_headers) -> None:
    session_id = _setup_session(client, admin_headers)
    create = client.post(
        f"/v1/sessions/{session_id}/deliverables",
        headers=candidate_headers,
        json={
            "content_markdown": "# My Report\nCandidate raw memo body.",
            "embedded_artifacts": [],
            "deliverable_type": "report",
            "content_json": {"memo": "structured"},
            "artifact_manifest": {},
        },
    )
    assert create.status_code == 201
    deliverable_id = create.json()["id"]

    submit = client.post(
        f"/v1/sessions/{session_id}/deliverables/{deliverable_id}/submit",
        headers=candidate_headers,
    )
    assert submit.status_code == 200

    events = session_repository.list_events(session_id)
    submitted = [e for e in events if e["event_type"] == "deliverable_submitted"]
    assert submitted
    payload = submitted[-1]["payload"]
    assert payload["deliverable_id"] == str(deliverable_id)
    assert payload["store"] == "deliverables"
    assert payload["field"] == "submission"
    assert payload["key"] == str(deliverable_id)
    assert "content_hash" not in payload
    assert "Candidate raw memo body." not in str(payload)  # reference only
