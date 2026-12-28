from helpers import FIXTURE_GENERATE, create_validated_case
from helpers import create_frozen_session, valid_publish_payload
from uuid import uuid4
import logging

from app.repositories.runtime import session_repository
from app.services.jobs import process_jobs_until_empty
from app.services.oral_responses import (
    get_oral_defense_requirement,
    resolve_template_id_for_session,
)
from bound_family import publish_bound
from generated_family import _published_generated_family


def test_oral_template_resolution_uses_frozen_instrument_not_policy(client):
    del client
    session = create_frozen_session(
        assessment_template_id="tpl_data_analyst",
        policy={"demo_template_id": "tpl_mutated_policy"},
    )

    assert resolve_template_id_for_session(session) == "tpl_data_analyst"


def test_oral_requirement_uses_frozen_scoring_policy_after_policy_mutation(
    client,
):
    del client
    session = create_frozen_session(
        policy={
            "oral_defense_required": False,
            "oral_required_clip_types": [],
            "oral_weight": 0,
        },
    )
    mutated = session.model_copy(
        update={
            "policy": {
                **session.policy,
                "oral_defense_required": True,
                "oral_required_clip_types": ["presentation"],
                "oral_weight": 0.9,
            }
        }
    )

    requirement = get_oral_defense_requirement(mutated)
    assert requirement.required is False
    assert requirement.required_clip_types == (
        "presentation",
        "follow_up_1",
        "follow_up_2",
    )
    assert requirement.weight == 0.0


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()


def _setup_session(client, admin_headers, reviewer_headers, *, raw_content_opt_in: bool = False):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Oral Response Test",
            "scenario": "Present your findings.",
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]

    gen = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": str(uuid4())},
        json=FIXTURE_GENERATE,
    )
    assert gen.status_code == 202
    family_id = _job_result(client, gen.json()["job_id"], admin_headers)["result"]["task_family"]["id"]

    review = client.post(
        f"/v1/task-families/{family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review.status_code == 200
    publish = publish_bound(
        client, family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert publish.status_code == 200

    session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": family_id,
            "candidate_id": "candidate_1",
            "policy": {
                "raw_content_opt_in": raw_content_opt_in,
                "oral_defense_required": False,
                "oral_required_clip_types": [],
            },
        },
    )
    assert session.status_code == 201
    return session.json()["id"]


def test_oral_response_rejects_post_submit_mutation_before_transcription(
    client,
    admin_headers,
    reviewer_headers,
    candidate_headers,
    monkeypatch,
):
    def forbidden_transcription(*args, **kwargs):
        raise AssertionError("transcription must not run for a closed session")

    monkeypatch.setattr(
        "app.services.oral_responses.transcribe_oral_response",
        forbidden_transcription,
    )
    session_id = _setup_session(client, admin_headers, reviewer_headers)
    session = session_repository.get_session(session_id)
    assert session is not None
    session_repository.save_session(session.model_copy(update={"status": "submitted"}))
    before_events = session_repository.list_events(session_id)

    response = client.post(
        f"/v1/sessions/{session_id}/oral-responses",
        headers=candidate_headers,
        data={"clip_type": "presentation", "duration_ms": "45000"},
        files={"file": ("presentation.webm", b"fake-webm-audio", "audio/webm")},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "candidate_session_mutation_closed"
    assert session_repository.list_events(session_id) == before_events


def test_create_and_list_oral_responses_records_transcript_and_events_when_raw_content_is_opted_in(
    client, admin_headers, reviewer_headers, candidate_headers, monkeypatch
):
    def fake_transcribe_oral_response(*args, **kwargs):
        return {
            "transcript_text": "The paid social drop is isolated to signup-to-activation.",
            "transcription_model": "gemini/gemini-3.7-flash",
            "request_id": "req-oral-1",
        }

    monkeypatch.setattr("app.services.oral_responses.transcribe_oral_response", fake_transcribe_oral_response)

    session_id = _setup_session(client, admin_headers, reviewer_headers, raw_content_opt_in=True)
    response = client.post(
        f"/v1/sessions/{session_id}/oral-responses",
        headers=candidate_headers,
        data={"clip_type": "presentation", "duration_ms": "45000"},
        files={"file": ("presentation.webm", b"fake-webm-audio", "audio/webm")},
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload["clip_type"] == "presentation"
    assert payload["duration_ms"] == 45000
    assert payload["mime_type"] == "audio/webm"
    assert payload["status"] == "transcribed"
    assert payload["transcript_text"].startswith("The paid social drop")
    assert payload["transcription_model"] == "gemini/gemini-3.7-flash"
    assert payload["request_id"] == "req-oral-1"
    assert payload["audio_retained"] is True

    listed = client.get(f"/v1/sessions/{session_id}/oral-responses", headers=reviewer_headers)
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1
    assert listed.json()["items"][0]["id"] == payload["id"]
    assert listed.json()["items"][0]["transcript_text"].startswith("The paid social drop")

    events = client.get(f"/v1/sessions/{session_id}/events", headers=candidate_headers)
    assert events.status_code == 200
    event_types = [item["event_type"] for item in events.json()["items"]]
    assert "oral_response_uploaded" in event_types
    assert "oral_response_transcribed" in event_types


def test_oral_response_discards_transcript_when_raw_content_is_not_opted_in(
    client, admin_headers, reviewer_headers, candidate_headers, monkeypatch
):
    def fake_transcribe_oral_response(*args, **kwargs):
        return {
            "transcript_text": "Sensitive candidate oral response with raw reasoning.",
            "transcription_model": "gemini/gemini-3.7-flash",
            "request_id": "req-oral-redacted",
        }

    monkeypatch.setattr("app.services.oral_responses.transcribe_oral_response", fake_transcribe_oral_response)

    session_id = _setup_session(client, admin_headers, reviewer_headers, raw_content_opt_in=False)
    response = client.post(
        f"/v1/sessions/{session_id}/oral-responses",
        headers=candidate_headers,
        data={"clip_type": "presentation", "duration_ms": "45000"},
        files={"file": ("presentation.webm", b"fake-webm-audio", "audio/webm")},
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload["status"] == "transcribed"
    assert payload["transcript_text"] == ""
    assert payload["audio_retained"] is False

    listed = client.get(f"/v1/sessions/{session_id}/oral-responses", headers=reviewer_headers)
    assert listed.status_code == 200
    listed_payload = listed.json()["items"][0]
    assert listed_payload["transcript_text"] == ""
    assert listed_payload["audio_retained"] is False

    events = client.get(f"/v1/sessions/{session_id}/events", headers=reviewer_headers)
    assert events.status_code == 200
    assert "Sensitive candidate oral response" not in str(events.json())


def test_transcription_failure_redacts_provider_detail_from_response_and_event(
    client, admin_headers, reviewer_headers, candidate_headers, monkeypatch, caplog
):
    private_marker = "alice@example.com SSN 123-45-6789"

    def failed_transcription(*args, **kwargs):
        raise RuntimeError(f"provider rejected transcript for {private_marker}")

    monkeypatch.setattr(
        "app.services.oral_responses.transcribe_oral_response",
        failed_transcription,
    )
    session_id = _setup_session(client, admin_headers, reviewer_headers)
    request_id = "oral-failure-correlation-1"

    with caplog.at_level(logging.ERROR, logger="aiw.oral_responses"):
        response = client.post(
            f"/v1/sessions/{session_id}/oral-responses",
            headers={**candidate_headers, "X-Request-Id": request_id},
            data={"clip_type": "presentation", "duration_ms": "45000"},
            files={"file": ("presentation.webm", b"fake-webm-audio", "audio/webm")},
        )

    assert response.status_code == 502
    assert response.json() == {
        "detail": "Oral response transcription failed",
        "error_code": "oral_transcription_failed",
        "error_detail": "Oral response transcription failed",
        "request_id": request_id,
    }
    failed_event = next(
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "oral_response_transcription_failed"
    )
    assert failed_event["payload"] == {
        "clip_type": "presentation",
        "question_id": None,
        "error_code": "oral_transcription_failed",
        "request_id": request_id,
    }
    assert private_marker not in str(failed_event["payload"])
    assert private_marker not in response.text
    assert private_marker not in caplog.text




def test_submit_blocks_when_required_oral_responses_are_missing(
    client, admin_headers, reviewer_headers, candidate_headers
):
    # A fixture family seeds the clips, so this session needs an authored family.
    family = _published_generated_family(client, admin_headers, reviewer_headers, idempotency_key="oral-required")
    session = client.post("/v1/sessions", headers=reviewer_headers, json={
        "task_family_id": family["id"],
        "candidate_id": "candidate_1",
        "policy": {
            "oral_defense_required": True,
            "oral_required_clip_types": ["presentation", "follow_up_1", "follow_up_2"],
        },
    })
    assert session.status_code == 201, session.text
    session_id = session.json()["id"]

    submit = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "I would pause the campaign and validate audience quality."},
    )
    assert submit.status_code == 409
    assert "oral_response_missing" in submit.json()["detail"]
