"""AEDT-prep appeal request endpoints (skeleton).

Covers the candidate-facing POST flow, the dual-visibility GET endpoints
(candidate sees own; reviewer sees all in tenant), and the reviewer
PATCH state machine that drives an appeal through resolution.
"""

from __future__ import annotations

from helpers import FIXTURE_GENERATE, create_validated_case
from helpers import valid_publish_payload

from app.core.security import issue_access_token
from app.services.jobs import process_jobs_until_empty
from bound_family import publish_bound


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _bootstrap_session(client, admin_headers, candidate_id: str = "candidate_1"):
    case_res = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": f"Appeals Case for {candidate_id}",
            "scenario": "Investigate KPI change.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace"],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]

    generate = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": f"appeal-gen-{candidate_id}"},
        json=FIXTURE_GENERATE,
    )
    assert generate.status_code == 202
    generated = _job_result(client, generate.json()["job_id"], admin_headers)
    task_family_id = generated["task_family"]["id"]

    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=admin_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review.status_code == 200
    publish = publish_bound(
        client, task_family_id,
        headers=admin_headers,
        json=valid_publish_payload(),
    )
    assert publish.status_code == 200

    session_res = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": candidate_id,
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert session_res.status_code == 201
    return session_res.json()["id"]


def _other_candidate_headers() -> dict[str, str]:
    token = issue_access_token(
        role="candidate", user_id="candidate_2", tenant_id="tenant_a"
    ).access_token
    return {"Authorization": f"Bearer {token}"}


def test_candidate_can_create_appeal_for_own_session(
    client, admin_headers, candidate_headers
):
    session_id = _bootstrap_session(client, admin_headers)

    response = client.post(
        "/v1/appeals",
        headers=candidate_headers,
        json={"session_id": session_id, "reason": "I disagree with the auto score."},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["session_id"] == session_id
    assert body["candidate_id"] == "candidate_1"
    assert body["status"] == "submitted"
    assert body["resolution_note"] is None
    assert body["resolved_by"] is None
    assert body["resolved_at"] is None


def test_candidate_cannot_appeal_someone_elses_session(
    client, admin_headers, candidate_headers
):
    other_session_id = _bootstrap_session(client, admin_headers, candidate_id="candidate_2")

    # Mask cross-candidate attempts as 404 to avoid leaking session ownership.
    response = client.post(
        "/v1/appeals",
        headers=candidate_headers,
        json={"session_id": other_session_id, "reason": "not mine"},
    )
    assert response.status_code == 404


def test_candidate_list_only_returns_own_appeals(
    client, admin_headers, candidate_headers
):
    own_session_id = _bootstrap_session(client, admin_headers)
    other_session_id = _bootstrap_session(client, admin_headers, candidate_id="candidate_2")

    own = client.post(
        "/v1/appeals",
        headers=candidate_headers,
        json={"session_id": own_session_id, "reason": "own appeal"},
    )
    assert own.status_code == 201
    other_headers = _other_candidate_headers()
    other = client.post(
        "/v1/appeals",
        headers=other_headers,
        json={"session_id": other_session_id, "reason": "other appeal"},
    )
    assert other.status_code == 201

    listing = client.get("/v1/appeals", headers=candidate_headers)
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert len(items) == 1
    assert items[0]["candidate_id"] == "candidate_1"


def test_reviewer_lists_all_tenant_appeals(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers)
    client.post(
        "/v1/appeals",
        headers=candidate_headers,
        json={"session_id": session_id, "reason": "first"},
    )

    other_session_id = _bootstrap_session(client, admin_headers, candidate_id="candidate_2")
    client.post(
        "/v1/appeals",
        headers=_other_candidate_headers(),
        json={"session_id": other_session_id, "reason": "second"},
    )

    listing = client.get("/v1/appeals", headers=admin_headers)
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert len(items) == 2


def test_reviewer_can_resolve_appeal(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers)
    create = client.post(
        "/v1/appeals",
        headers=candidate_headers,
        json={"session_id": session_id, "reason": "review please"},
    )
    appeal_id = create.json()["id"]

    in_review = client.patch(
        f"/v1/appeals/{appeal_id}",
        headers=admin_headers,
        json={"status": "under_review"},
    )
    assert in_review.status_code == 200
    assert in_review.json()["status"] == "under_review"
    # Non-terminal transitions don't stamp resolved_by/resolved_at.
    assert in_review.json()["resolved_by"] is None
    assert in_review.json()["resolved_at"] is None

    resolved = client.patch(
        f"/v1/appeals/{appeal_id}",
        headers=admin_headers,
        json={"status": "resolved", "resolution_note": "human review affirmed score"},
    )
    assert resolved.status_code == 200
    body = resolved.json()
    assert body["status"] == "resolved"
    assert body["resolution_note"] == "human review affirmed score"
    # Terminal transition stamps the reviewer and timestamp.
    assert body["resolved_by"] is not None
    assert body["resolved_at"] is not None


def test_moving_appeal_to_under_review_opens_remediation_review(
    client, admin_headers, candidate_headers
):
    # Audit #26 — an appeal entering review must produce a real remediation
    # action (a human-review-queue entry linked to the contested session), not
    # just a status string.
    session_id = _bootstrap_session(client, admin_headers)
    create = client.post(
        "/v1/appeals",
        headers=candidate_headers,
        json={"session_id": session_id, "reason": "the auto score is wrong"},
    )
    appeal_id = create.json()["id"]

    # No review is queued for the session before the appeal is taken up.
    pre = client.get("/v1/employer/review-queue", headers=admin_headers)
    assert all(item["session_id"] != session_id for item in pre.json()["items"])

    moved = client.patch(
        f"/v1/appeals/{appeal_id}",
        headers=admin_headers,
        json={"status": "under_review"},
    )
    assert moved.status_code == 200

    item = client.get(f"/v1/submissions/{session_id}", headers=admin_headers)
    assert item.status_code == 200
    body = item.json()["item"]
    assert body["status"] == "open"
    # The review links back to the appeal that triggered it.
    assert appeal_id in body["reason"]


def test_resolved_appeal_cannot_be_reopened(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers)
    create = client.post(
        "/v1/appeals",
        headers=candidate_headers,
        json={"session_id": session_id, "reason": "see above"},
    )
    appeal_id = create.json()["id"]

    client.patch(
        f"/v1/appeals/{appeal_id}",
        headers=admin_headers,
        json={"status": "resolved", "resolution_note": "done"},
    )
    second = client.patch(
        f"/v1/appeals/{appeal_id}",
        headers=admin_headers,
        json={"status": "under_review"},
    )
    assert second.status_code == 409


def test_candidate_cannot_patch_appeal(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers)
    create = client.post(
        "/v1/appeals",
        headers=candidate_headers,
        json={"session_id": session_id, "reason": "patch attempt"},
    )
    appeal_id = create.json()["id"]

    response = client.patch(
        f"/v1/appeals/{appeal_id}",
        headers=candidate_headers,
        json={"status": "resolved"},
    )
    # require_roles enforces reviewer-only on the PATCH route — candidates get 403.
    assert response.status_code == 403
