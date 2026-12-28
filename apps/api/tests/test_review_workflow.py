from app.services.jobs import process_jobs_until_empty
from helpers import (
    FIXTURE_GENERATE,
    append_test_scoring_events,
    create_validated_case,
    valid_publish_payload,
)
from stored_steps import store_steps_score
from bound_family import publish_bound


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _create_generated_task_family(client, admin_headers):
    case_response = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Review Workflow Case",
            "scenario": "Analyze conversion drop and explain uncertainty.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "copilot"],
        },
    )
    assert case_response.status_code == 201
    case_id = case_response.json()["id"]

    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "review-workflow-gen-1"},
        json=FIXTURE_GENERATE,
    )
    assert generated.status_code == 202
    return _job_result(client, generated.json()["job_id"], admin_headers)["task_family"]["id"]


def _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers):
    task_family_id = _create_generated_task_family(client, admin_headers)

    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "rubric and variants look correct"},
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
        headers=reviewer_headers,
        json={"task_family_id": task_family_id, "candidate_id": "candidate_1", "policy": {"raw_content_opt_in": False}},
    )
    assert session.status_code == 201
    session_id = session.json()["id"]

    append_test_scoring_events(
        session_id,
        [
            {
                "event_type": "assistant_message",
                "payload": {
                    "allowed": True,
                    "message": "Help me review this result.",
                    "reply": "Check the source evidence.",
                },
            }
        ],
        producer="assistant",
    )
    append_test_scoring_events(
        session_id,
        [{"event_type": "sql_query_error", "payload": {}}],
        producer="execution_runtime",
    )

    submit = client.post(f"/v1/sessions/{session_id}/submit", headers=candidate_headers, json={"final_response": "answer"})
    assert submit.status_code == 200

    store_steps_score(session_id)
    return session_id


def test_publish_requires_approved_review_state(client, admin_headers, reviewer_headers):
    task_family_id = _create_generated_task_family(client, admin_headers)

    publish_without_review = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert publish_without_review.status_code == 400

    approve = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert approve.status_code == 200
    assert approve.json()["status"] == "approved"

    publish = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(approver_note="ship it"),
    )
    assert publish.status_code == 200
    assert publish.json()["status"] == "published"
    assert publish.json()["template_lifecycle_status"] == "active"
    assert publish.json()["validity_review"]["approved"] is True
    assert publish.json()["governance_policy"]["ai_mode"] == "allowed"


def test_publish_with_governance_only(client, admin_headers, reviewer_headers):
    task_family_id = _create_generated_task_family(client, admin_headers)
    approve = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert approve.status_code == 200

    publish = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json={"governance_policy": valid_publish_payload()["governance_policy"]},
    )
    assert publish.status_code == 200
    assert publish.json()["status"] == "published"
    assert publish.json()["validity_review"] is None
    assert publish.json()["governance_policy"]["locked_at"]


def test_template_lifecycle_supports_review_deprecate_archive(client, admin_headers, reviewer_headers):
    task_family_id = _create_generated_task_family(client, admin_headers)

    approve = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert approve.status_code == 200
    assert approve.json()["template_lifecycle_status"] == "approved"

    publish = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert publish.status_code == 200
    assert publish.json()["template_lifecycle_status"] == "active"

    under_review = client.post(
        f"/v1/task-families/{task_family_id}/lifecycle",
        headers=reviewer_headers,
        json={
            "template_lifecycle_status": "under_review",
            "change_reason": "quarterly fairness review",
        },
    )
    assert under_review.status_code == 200
    assert under_review.json()["template_lifecycle_status"] == "under_review"

    deprecated = client.post(
        f"/v1/task-families/{task_family_id}/lifecycle",
        headers=reviewer_headers,
        json={
            "template_lifecycle_status": "deprecated",
            "change_reason": "replacement template approved",
        },
    )
    assert deprecated.status_code == 200
    assert deprecated.json()["template_lifecycle_status"] == "deprecated"

    archived = client.post(
        f"/v1/task-families/{task_family_id}/lifecycle",
        headers=reviewer_headers,
        json={
            "template_lifecycle_status": "archived",
            "change_reason": "retention window closed",
        },
    )
    assert archived.status_code == 200
    assert archived.json()["template_lifecycle_status"] == "archived"


def test_template_lifecycle_requires_deprecation_before_archive(client, admin_headers, reviewer_headers):
    task_family_id = _create_generated_task_family(client, admin_headers)

    archived = client.post(
        f"/v1/task-families/{task_family_id}/lifecycle",
        headers=reviewer_headers,
        json={
            "template_lifecycle_status": "archived",
            "change_reason": "skip deprecation",
        },
    )
    assert archived.status_code == 400
    assert "deprecated before archive" in archived.json()["detail"]


def test_submission_review_resolves_human_review_queue_item(
    client,
    admin_headers,
    reviewer_headers,
    candidate_headers,
):
    session_id = _create_scored_session(client, admin_headers, reviewer_headers, candidate_headers)

    queue = client.get("/v1/employer/review-queue", headers=reviewer_headers)
    assert queue.status_code == 200
    items = queue.json()["items"]
    assert any(item["session_id"] == session_id for item in items)

    item = client.get(f"/v1/submissions/{session_id}", headers=reviewer_headers)
    assert item.status_code == 200
    assert item.json()["item"]["status"] == "open"

    resolve = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 100, "score": 4}
            ],
            "decision": "approved",
            "reviewer_note": "confirmed needs-review risk and kept original score",
        },
    )
    assert resolve.status_code == 201
    assert resolve.json()["decision"] == "approved"

    queue_after = client.get("/v1/employer/review-queue", headers=reviewer_headers)
    assert queue_after.status_code == 200
    assert all(item["session_id"] != session_id for item in queue_after.json()["items"])
