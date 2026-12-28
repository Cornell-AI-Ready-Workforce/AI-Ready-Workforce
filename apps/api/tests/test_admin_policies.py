from datetime import datetime, timedelta, timezone

from helpers import (
    FIXTURE_GENERATE,
    append_test_client_observations,
    create_validated_case,
    valid_publish_payload,
)

from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.services.jobs import process_jobs_until_empty
from bound_family import publish_bound


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _bootstrap_published_task_family(client, admin_headers):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Retention Analysis Case",
            "scenario": "Analyze retention behavior and recommend next checks.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "dashboard_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "dashboard_workspace", "copilot"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]
    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "admin-policy-gen-1"},
        json=FIXTURE_GENERATE,
    )
    assert generated.status_code == 202
    task_family_id = _job_result(client, generated.json()["job_id"], admin_headers)["task_family"]["id"]

    reviewed = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=admin_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert reviewed.status_code == 200
    published = publish_bound(
        client, task_family_id,
        headers=admin_headers,
        json=valid_publish_payload(),
    )
    assert published.status_code == 200
    return task_family_id


def _expire_session(session_id: str, *, days_old: int = 3) -> None:
    from app.repositories.store import store

    created_at = datetime.now(timezone.utc) - timedelta(days=days_old)
    session_key = next(key for key in store.sessions if str(key) == session_id)
    row = store.sessions[session_key]
    row["created_at"] = created_at.isoformat()
    row["updated_at"] = created_at.isoformat()
    store.sessions[session_key] = row


def _raw_html_surface_event_payload() -> dict:
    return {
        "source": "html_work_surface",
        "surface_id": "retention_surface",
        "html_surface_source_id": "retention.html",
        "surface_message_type": "surface.submitted",
        "stage_id": "stage_retention",
        "deliverable_id": "memo",
        "outputs": {
            "memo": "sensitive event memo",
            "analysis": "sensitive event analysis",
        },
        "payload": {
            "submitted_by": "html_surface",
            "surface_id": "retention_surface",
        },
        "final_response": "sensitive event memo",
    }


def test_admin_policy_defaults_and_patch(client, admin_headers, reviewer_headers):
    default_policy = client.get("/v1/admin/policies", headers=admin_headers)
    assert default_policy.status_code == 200
    assert default_policy.json()["raw_content_default_opt_in"] is False
    assert default_policy.json()["default_retention_ttl_days"] == 1095

    forbidden = client.patch(
        "/v1/admin/policies",
        headers=reviewer_headers,
        json={"default_retention_ttl_days": 45},
    )
    assert forbidden.status_code == 403

    updated = client.patch(
        "/v1/admin/policies",
        headers=admin_headers,
        json={"default_retention_ttl_days": 45, "max_retention_ttl_days": 120},
    )
    assert updated.status_code == 200
    assert updated.json()["default_retention_ttl_days"] == 45
    assert updated.json()["max_retention_ttl_days"] == 120


def test_session_creation_uses_admin_policy_defaults(client, admin_headers):
    task_family_id = _bootstrap_published_task_family(client, admin_headers)
    updated = client.patch(
        "/v1/admin/policies",
        headers=admin_headers,
        json={"default_retention_ttl_days": 10},
    )
    assert updated.status_code == 200

    session = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={"task_family_id": task_family_id, "candidate_id": "candidate_1", "policy": {"raw_content_opt_in": False}},
    )
    assert session.status_code == 201
    assert session.json()["policy"]["retention_ttl_days"] == 10


def test_admin_can_purge_expired_raw_content(client, admin_headers, candidate_headers, monkeypatch):
    def fake_transcribe_oral_response(*args, **kwargs):
        return {
            "transcript_text": "sensitive oral transcript body",
            "transcription_model": "gemini/gemini-3.7-flash",
            "request_id": "req-retention-oral",
        }

    monkeypatch.setattr("app.services.oral_responses.transcribe_oral_response", fake_transcribe_oral_response)

    task_family_id = _bootstrap_published_task_family(client, admin_headers)

    session = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": True, "retention_ttl_days": 1},
        },
    )
    assert session.status_code == 201
    session_id = session.json()["id"]

    deliverable = client.post(
        f"/v1/sessions/{session_id}/deliverables",
        headers=candidate_headers,
        json={
            "content_markdown": "sensitive deliverable body",
            "content_json": {"memo": "sensitive structured deliverable"},
        },
    )
    assert deliverable.status_code == 201
    deliverable_id = deliverable.json()["id"]
    assert deliverable.json()["raw_content_retained"] is True
    oral = client.post(
        f"/v1/sessions/{session_id}/oral-responses",
        headers=candidate_headers,
        data={"clip_type": "presentation", "duration_ms": "45000"},
        files={"file": ("presentation.webm", b"fake-webm-audio", "audio/webm")},
    )
    assert oral.status_code == 201
    assert oral.json()["transcript_text"] == "sensitive oral transcript body"
    assert oral.json()["audio_retained"] is True

    append_test_client_observations(
        session_id,
        [
            {
                "event_type": "html_surface_submitted",
                "payload": _raw_html_surface_event_payload(),
            }
        ],
    )
    events_before = client.get(
        f"/v1/sessions/{session_id}/events?event_type=html_surface_submitted",
        headers=admin_headers,
    )
    assert events_before.status_code == 200
    # WS10 A2: html_surface raw outputs are sanitized at ingest, never entering the stream.
    before_payload = events_before.json()["items"][0]["payload"]
    assert "outputs" not in before_payload
    assert before_payload["output_keys"] == ["analysis", "memo"]

    submit = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "sensitive answer body"},
    )
    assert submit.status_code == 200

    with SessionLocal() as db:
        db.add(
            LLMCallRecordModel(
                id="llm-retention-1",
                tenant_id="tenant_a",
                agent_type="evaluator",
                provider="litellm",
                model_id_called="anthropic/claude-opus-4-6",
                model_id_served="bedrock/global.anthropic.claude-opus-4-6-v1",
                purpose="score_dimension",
                session_id=session_id,
                job_id="score-job-retention",
                request_fingerprint="1" * 64,
                request_params={},
                raw_response_body='{"key":"data_hygiene","score":4,"rationale":"sensitive evaluator body"}',
                latency_ms=90,
                prompt_tokens=10,
                completion_tokens=5,
                total_tokens=15,
            )
        )
        db.commit()

    _expire_session(session_id)

    purge = client.post("/v1/admin/policies/purge-expired", headers=admin_headers, json={})
    assert purge.status_code == 200
    purge_payload = purge.json()
    assert purge_payload["purged_sessions"] == 1
    assert purge_payload["dry_run"] is False
    assert purge_payload["purge_run_id"]
    assert purge_payload["purged_session_ids"] == [session_id]
    assert purge_payload["proof"][0]["session_id"] == session_id
    assert purge_payload["proof"][0]["expired_at"]
    assert purge_payload["proof"][0]["final_response_purged"] is True
    assert purge_payload["proof"][0]["deliverables_purged"] == 1
    assert purge_payload["proof"][0]["oral_responses_purged"] == 1
    # Append-only: no event row is mutated by purge, so nothing is event-payload purged.
    assert purge_payload["proof"][0]["event_payloads_purged"] == 0
    assert purge_payload["proof"][0]["llm_call_bodies_purged"] == 1
    assert purge_payload["proof"][0]["post_purge_verified"] is True
    assert purge_payload["proof"][0]["remaining_raw_content_fields"] == []

    session_after = client.get(f"/v1/sessions/{session_id}", headers=admin_headers)
    assert session_after.status_code == 200
    assert session_after.json().get("final_response") in (None, "")

    deliverable_after = client.get(
        f"/v1/sessions/{session_id}/deliverables/{deliverable_id}",
        headers=admin_headers,
    )
    assert deliverable_after.status_code == 200
    deliverable_payload = deliverable_after.json()
    assert deliverable_payload["content_markdown"] == ""
    assert deliverable_payload["content_json"] == {}
    assert deliverable_payload["raw_content_retained"] is False

    oral_after = client.get(f"/v1/sessions/{session_id}/oral-responses", headers=admin_headers)
    assert oral_after.status_code == 200
    oral_payload = oral_after.json()["items"][0]
    assert oral_payload["transcript_text"] == ""
    assert oral_payload["audio_retained"] is False

    events_after = client.get(
        f"/v1/sessions/{session_id}/events?event_type=html_surface_submitted",
        headers=admin_headers,
    )
    assert events_after.status_code == 200
    event_payload = events_after.json()["items"][0]["payload"]
    assert "outputs" not in event_payload
    assert "payload" not in event_payload
    assert "final_response" not in event_payload
    assert event_payload["output_keys"] == ["analysis", "memo"]
    assert event_payload["output_text_lengths"] == {
        "analysis": len("sensitive event analysis"),
        "memo": len("sensitive event memo"),
    }
    assert event_payload["payload_keys"] == ["submitted_by", "surface_id"]
    assert event_payload["surface_id"] == "retention_surface"

    # Append-only: purge records a raw_content_purged fact rather than rewriting events.
    purged_markers = client.get(
        f"/v1/sessions/{session_id}/events?event_type=raw_content_purged",
        headers=admin_headers,
    )
    assert purged_markers.status_code == 200
    marker_items = purged_markers.json()["items"]
    assert len(marker_items) == 1
    assert marker_items[0]["payload"]["cleared"]["final_response"] is True
    assert marker_items[0]["payload"]["cleared"]["deliverables"] == 1

    with SessionLocal() as db:
        retained_call = db.get(LLMCallRecordModel, "llm-retention-1")
    assert retained_call is not None
    assert retained_call.raw_response_body == ""
    assert retained_call.raw_body_purged_at is not None
    assert retained_call.prompt_tokens == 10
    assert retained_call.total_tokens == 15

    audit_logs = client.get("/v1/audit-logs?action=purge_expired", headers=admin_headers)
    assert audit_logs.status_code == 200
    entries = audit_logs.json()["items"]
    assert entries
    metadata = entries[-1]["metadata"]
    assert metadata["purge_run_id"] == purge_payload["purge_run_id"]
    assert metadata["purged_session_ids"] == [session_id]
    assert metadata["proof"][0]["session_id"] == session_id
    assert metadata["proof"][0]["deliverables_purged"] == 1
    assert metadata["proof"][0]["oral_responses_purged"] == 1
    assert metadata["proof"][0]["event_payloads_purged"] == 0
    assert metadata["proof"][0]["llm_call_bodies_purged"] == 1
    assert metadata["proof"][0]["post_purge_verified"] is True
    assert metadata["proof"][0]["remaining_raw_content_fields"] == []


def test_purge_expired_raw_content_dry_run_reports_without_mutating(
    client,
    admin_headers,
    candidate_headers,
):
    task_family_id = _bootstrap_published_task_family(client, admin_headers)

    session = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": True, "retention_ttl_days": 1},
        },
    )
    assert session.status_code == 201
    session_id = session.json()["id"]

    submit = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "sensitive answer body"},
    )
    assert submit.status_code == 200
    _expire_session(session_id)

    purge = client.post("/v1/admin/policies/purge-expired", headers=admin_headers, json={"dry_run": True})
    assert purge.status_code == 200
    purge_payload = purge.json()
    assert purge_payload["purged_sessions"] == 1
    assert purge_payload["dry_run"] is True
    assert purge_payload["proof"][0]["session_id"] == session_id
    assert purge_payload["proof"][0]["final_response_purged"] is True
    assert purge_payload["proof"][0]["event_payloads_purged"] == 0
    assert purge_payload["proof"][0]["post_purge_verified"] is False

    # Dry run mutates nothing: content intact and no raw_content_purged fact appended.
    session_after = client.get(f"/v1/sessions/{session_id}", headers=admin_headers)
    assert session_after.json().get("final_response") == "sensitive answer body"
    markers = client.get(
        f"/v1/sessions/{session_id}/events?event_type=raw_content_purged",
        headers=admin_headers,
    )
    assert markers.status_code == 200
    assert markers.json()["items"] == []
