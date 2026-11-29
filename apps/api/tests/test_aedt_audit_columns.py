"""AEDT-prep audit columns: tool_version_at_decision + notice_delivered_at.

The two columns travel together as the minimum bookkeeping needed to support
a NYC AEDT or EEOC audit:

- ``tool_version_at_decision`` is stamped on a session at create time so that
  every downstream artifact (score, human review) can reproduce *which*
  platform version produced the decision, even after we ship a new release.
- ``notice_delivered_at`` records when the candidate acknowledged the
  pre-assessment notice; the session-level field is set the first time a
  ``notice_acknowledged`` event is ingested and is then snapshotted onto
  ScoreResult and HumanReviewRecord rows at the moment those rows are written.
"""

from __future__ import annotations

from helpers import create_validated_case
from helpers import valid_publish_payload

from app.core.config import get_settings
from app.services.jobs import process_jobs_until_empty
from bound_family import publish_bound


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _bootstrap_session(client, admin_headers):
    case_res = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "AEDT Audit Columns Case",
            "scenario": "Investigate KPI change and justify escalation.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "dashboard_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "dashboard_workspace", "copilot"],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]

    generate = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "aedt-audit-gen-1"},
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
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert session_res.status_code == 201
    return session_res.json()


def test_session_create_stamps_tool_version_at_decision(client, admin_headers):
    session = _bootstrap_session(client, admin_headers)

    # New sessions carry the running platform version and an unset notice timestamp.
    assert session["tool_version_at_decision"] == get_settings().api_version
    assert session["notice_delivered_at"] is None


def test_notice_acknowledged_event_flips_notice_delivered_at(
    client, admin_headers, candidate_headers
):
    session_id = _bootstrap_session(client, admin_headers)["id"]

    # Pre-acknowledgement: notice timestamp is unset.
    detail = client.get(f"/v1/sessions/{session_id}", headers=admin_headers)
    assert detail.status_code == 200
    assert detail.json()["notice_delivered_at"] is None

    ingest = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={"events": [{"event_type": "notice_acknowledged", "payload": {}}]},
    )
    assert ingest.status_code == 202

    after = client.get(f"/v1/sessions/{session_id}", headers=admin_headers)
    assert after.status_code == 200
    first_timestamp = after.json()["notice_delivered_at"]
    assert first_timestamp is not None

    # A second acknowledgement must NOT overwrite the original timestamp —
    # the audit field records the FIRST notice delivery, not the latest replay.
    second = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={"events": [{"event_type": "notice_acknowledged", "payload": {}}]},
    )
    assert second.status_code == 202

    final = client.get(f"/v1/sessions/{session_id}", headers=admin_headers)
    assert final.json()["notice_delivered_at"] == first_timestamp


def test_unrelated_events_do_not_set_notice_delivered_at(
    client, admin_headers, candidate_headers
):
    session_id = _bootstrap_session(client, admin_headers)["id"]

    ingest = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={
            "events": [
                {"event_type": "preflight_completed", "payload": {}},
            ]
        },
    )
    assert ingest.status_code == 202

    after = client.get(f"/v1/sessions/{session_id}", headers=admin_headers)
    assert after.json()["notice_delivered_at"] is None


def test_human_review_inherits_audit_columns_from_session(
    client, admin_headers, candidate_headers
):
    session_id = _bootstrap_session(client, admin_headers)["id"]

    # Acknowledge the notice so the session has both audit columns populated.
    client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={"events": [{"event_type": "notice_acknowledged", "payload": {}}]},
    )

    review_get = client.get(f"/v1/reports/{session_id}/human-review", headers=admin_headers)
    assert review_get.status_code == 200
    review_payload = review_get.json()
    # GET-without-existing returns a synthesized record snapshot from the session.
    assert review_payload["tool_version_at_decision"] == get_settings().api_version
    assert review_payload["notice_delivered_at"] is not None

    update = client.put(
        f"/v1/reports/{session_id}/human-review",
        headers=admin_headers,
        json={"notes_markdown": "looks good", "tags": ["ok"]},
    )
    assert update.status_code == 200
    persisted = update.json()
    # Persisted record carries the same snapshot — the audit fields are written
    # eagerly so an auditor doesn't need to chase the session row later.
    assert persisted["tool_version_at_decision"] == get_settings().api_version
    assert persisted["notice_delivered_at"] == review_payload["notice_delivered_at"]
