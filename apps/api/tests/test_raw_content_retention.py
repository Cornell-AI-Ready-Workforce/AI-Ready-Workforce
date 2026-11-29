"""WS10 A2 (criterion 4) — retention is append-only.

Purging expired raw content appends a ``raw_content_purged`` fact and clears the
referenced bodies in their own stores; it never rewrites a prior event row. A
post-purge replay read of a cleared LLM body fails with an explicit cache-miss
(``RawContentPurged``) rather than silently returning empty. A configured
retention floor (Decision 2, "through November") holds the whole purge run.
"""

import hashlib
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from helpers import append_test_client_observations

from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.models.sessions import SessionModel
from app.services import raw_content_retention
from app.db.llm_call_records import RawContentPurged, read_raw_response_body_for_replay
from app.repositories.store import store

from test_admin_policies import (
    _bootstrap_published_task_family,
    _expire_session,
    _raw_html_surface_event_payload,
)


def _prior_event_rows(session_id: str) -> list[dict]:
    """The stored event rows, envelope + payload, ordered by position."""
    return [
        {
            "id": row["id"],
            "stream_position": row["stream_position"],
            "event_type": row["event_type"],
            "payload": row["payload"],
            "occurred_at": row["occurred_at"],
            "actor": row["actor"],
            "producer_event_id": row["producer_event_id"],
        }
        for row in store.session_events.get(session_id, [])
    ]


def _seed_expired_session_with_raw_content(client, admin_headers, candidate_headers) -> str:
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

    artifact_id = str(uuid4())
    revision_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    store.candidate_workspace_artifacts[artifact_id] = {
        "artifact_id": artifact_id,
        "tenant_id": "tenant_a",
        "session_id": session_id,
        "artifact_type": "document",
        "title": "candidate-memo.md",
        "status": "candidate_owned",
        "latest_revision_id": revision_id,
        "created_by_actor": "candidate",
        "created_at": created_at,
        "updated_at": created_at,
    }
    store.candidate_workspace_artifact_revisions[revision_id] = {
        "revision_id": revision_id,
        "tenant_id": "tenant_a",
        "session_id": session_id,
        "artifact_id": artifact_id,
        "parent_revision_id": None,
        "revision_number": 1,
        "content": "sensitive candidate workspace revision",
        "content_hash": "a" * 64,
        "metadata": {"path": "candidate-memo.md"},
        "created_by_actor": "candidate",
        "created_by_subject": "candidate_1",
        "creation_reason": "candidate_save",
        "created_from_changeset_id": None,
        "client_save_id": str(uuid4()),
        "content_purged_at": None,
        "created_at": created_at,
    }
    dictation_audio = b"sensitive composer dictation audio"
    dictation_transcript = "sensitive composer dictation transcript"
    receipt_id = str(uuid4())
    store.workspace_dictation_recordings[receipt_id] = {
        "receipt_id": receipt_id,
        "tenant_id": "tenant_a",
        "session_id": session_id,
        "status": "transcribed",
        "mime_type": "audio/webm",
        "duration_ms": 1000,
        "size_bytes": len(dictation_audio),
        "audio_sha256": hashlib.sha256(dictation_audio).hexdigest(),
        "transcript_text": dictation_transcript,
        "transcript_sha256": hashlib.sha256(
            dictation_transcript.encode()
        ).hexdigest(),
        "provider": "openai",
        "model": "test-transcriber",
        "provider_request_id": "dictation-provider-request-retention",
        "error_code": None,
        "audio_retained": True,
        "audio_bytes": dictation_audio,
        "raw_content_purged_at": None,
        "created_at": created_at,
        "updated_at": created_at,
    }

    append_test_client_observations(
        session_id,
        [
            {
                "event_type": "html_surface_submitted",
                "payload": _raw_html_surface_event_payload(),
            }
        ],
    )

    deliverable = client.post(
        f"/v1/sessions/{session_id}/deliverables",
        headers=candidate_headers,
        json={
            "content_markdown": "sensitive deliverable body",
            "content_json": {"memo": "sensitive structured deliverable"},
        },
    )
    assert deliverable.status_code == 201
    submit = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "sensitive answer body"},
    )
    assert submit.status_code == 200

    with SessionLocal() as db:
        db.add(
            LLMCallRecordModel(
                id="llm-retention-append-1",
                tenant_id="tenant_a",
                agent_type="evaluator",
                provider="litellm",
                model_id_called="anthropic/claude-opus-4-6",
                model_id_served="bedrock/global.anthropic.claude-opus-4-6-v1",
                purpose="score_dimension",
                session_id=session_id,
                job_id="score-job-retention-append",
                request_fingerprint="2" * 64,
                request_params={
                    "prompt_messages": [
                        {"role": "user", "content": "sensitive evaluator prompt"}
                    ]
                },
                raw_response_body='{"key":"data_hygiene","score":4,"rationale":"sensitive evaluator body"}',
                thought_heading="Weighing Sensitive Budget Details",
                latency_ms=90,
                prompt_tokens=10,
                completion_tokens=5,
                total_tokens=15,
            )
        )
        db.commit()

    return session_id


def test_ingest_always_sanitizes_html_surface_raw_content(client, admin_headers, candidate_headers):
    """Content-by-reference: raw work-surface bodies never land in an event, even opt-in."""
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

    append_test_client_observations(
        session_id,
        [
            {
                "event_type": "html_surface_submitted",
                "payload": _raw_html_surface_event_payload(),
            }
        ],
    )

    events = client.get(
        f"/v1/sessions/{session_id}/events?event_type=html_surface_submitted",
        headers=admin_headers,
    )
    assert events.status_code == 200
    payload = events.json()["items"][0]["payload"]
    assert "outputs" not in payload
    assert "final_response" not in payload
    assert payload["output_keys"] == ["analysis", "memo"]


def test_purge_appends_raw_content_purged_without_rewriting_prior_events(
    client, admin_headers, candidate_headers
):
    session_id = _seed_expired_session_with_raw_content(client, admin_headers, candidate_headers)
    revision_before = next(
        row
        for row in store.candidate_workspace_artifact_revisions.values()
        if row["session_id"] == session_id
    )
    dictation_before = next(
        row
        for row in store.workspace_dictation_recordings.values()
        if row["session_id"] == session_id
    )

    before = _prior_event_rows(session_id)
    assert before, "expected a prior event stream to exist before purge"
    assert all(row["event_type"] != "raw_content_purged" for row in before)

    _expire_session(session_id)
    purge = client.post("/v1/admin/policies/purge-expired", headers=admin_headers, json={})
    assert purge.status_code == 200
    proof = purge.json()["proof"][0]
    assert proof["final_response_purged"] is True
    assert proof["deliverables_purged"] == 1
    # Append-only: no event row is mutated during purge, so nothing is "event-payload purged".
    assert proof["event_payloads_purged"] == 0
    assert proof["llm_call_bodies_purged"] == 1
    assert proof["artifact_revisions_purged"] == 1
    assert proof["workspace_dictation_recordings_purged"] == 1
    assert proof["post_purge_verified"] is True

    revision_after = store.candidate_workspace_artifact_revisions[
        revision_before["revision_id"]
    ]
    assert revision_after["content"] is None
    assert revision_after["content_purged_at"] is not None
    for immutable_field in (
        "revision_id",
        "artifact_id",
        "parent_revision_id",
        "revision_number",
        "content_hash",
        "created_by_actor",
        "created_by_subject",
        "creation_reason",
        "created_at",
    ):
        assert revision_after[immutable_field] == revision_before[immutable_field]

    dictation_after = store.workspace_dictation_recordings[
        dictation_before["receipt_id"]
    ]
    assert dictation_after["audio_bytes"] is None
    assert dictation_after["audio_retained"] is False
    assert dictation_after["transcript_text"] is None
    assert dictation_after["raw_content_purged_at"] is not None
    for immutable_field in (
        "receipt_id",
        "session_id",
        "status",
        "mime_type",
        "duration_ms",
        "size_bytes",
        "audio_sha256",
        "transcript_sha256",
        "provider",
        "model",
        "provider_request_id",
        "created_at",
    ):
        assert dictation_after[immutable_field] == dictation_before[immutable_field]

    after = _prior_event_rows(session_id)
    # Every prior row is byte-identical; exactly one new event is appended at the tail.
    assert after[: len(before)] == before
    assert len(after) == len(before) + 1
    appended = after[-1]
    assert appended["event_type"] == "raw_content_purged"
    assert appended["actor"] == "system"
    assert appended["stream_position"] == before[-1]["stream_position"] + 1
    with SessionLocal() as db:
        llm_record = db.get(LLMCallRecordModel, "llm-retention-append-1")
        assert llm_record is not None
        assert "prompt_messages" not in llm_record.request_params
        assert llm_record.thought_heading is None
        session_row = db.get(SessionModel, session_id)
        assert session_row is not None
        assert session_row.raw_content_purged_at is not None
    cleared = appended["payload"]["cleared"]
    assert cleared["final_response"] is True
    assert cleared["deliverables"] == 1
    assert cleared["workspace_dictation_recordings"] == 1
    assert cleared["llm_call_bodies"] == 1
    assert cleared["artifact_revisions"] == 1


def test_post_purge_replay_read_fails_with_explicit_cache_miss(
    client, admin_headers, candidate_headers
):
    session_id = _seed_expired_session_with_raw_content(client, admin_headers, candidate_headers)

    # Before purge, the replay read serves the cached body verbatim.
    assert (
        read_raw_response_body_for_replay(tenant_id="tenant_a", record_id="llm-retention-append-1")
        == '{"key":"data_hygiene","score":4,"rationale":"sensitive evaluator body"}'
    )

    _expire_session(session_id)
    purge = client.post("/v1/admin/policies/purge-expired", headers=admin_headers, json={})
    assert purge.status_code == 200

    # After purge the body is gone; a replay read fails explicitly (not silent empty).
    with pytest.raises(RawContentPurged):
        read_raw_response_body_for_replay(tenant_id="tenant_a", record_id="llm-retention-append-1")

    # A never-recorded body is a distinct miss, not a purge.
    with pytest.raises(LookupError):
        read_raw_response_body_for_replay(tenant_id="tenant_a", record_id="llm-never-recorded")


def test_retention_floor_holds_the_whole_purge_run(
    client, admin_headers, candidate_headers, monkeypatch
):
    session_id = _seed_expired_session_with_raw_content(client, admin_headers, candidate_headers)
    _expire_session(session_id)

    # Decision 2: raw content is retained through the configured floor (e.g. November),
    # so an otherwise-expired session is not purged while the floor is active.
    future_floor = (datetime.now(timezone.utc) + timedelta(days=365)).date()
    monkeypatch.setattr(raw_content_retention, "retention_floor", lambda: future_floor)

    purge = client.post("/v1/admin/policies/purge-expired", headers=admin_headers, json={})
    assert purge.status_code == 200
    body = purge.json()
    assert body["purged_sessions"] == 0
    assert body["proof"] == []

    # Content is intact and no purge marker was appended.
    session_after = client.get(f"/v1/sessions/{session_id}", headers=admin_headers)
    assert session_after.json().get("final_response") == "sensitive answer body"
    assert all(row["event_type"] != "raw_content_purged" for row in _prior_event_rows(session_id))


@pytest.mark.parametrize("opt_in", [True, False])
def test_feedback_content_obeys_retention_policy(client, admin_headers, candidate_headers, opt_in):
    from app.services.raw_content_retention import read_feedback_content
    from app.repositories.feedback_content import retain_feedback_content
    from app.events import content_reference
    from app.repositories.runtime import session_repository
    session_id = _seed_expired_session_with_raw_content(client, admin_headers, candidate_headers)
    instance_id = str(uuid4())
    with SessionLocal.begin() as db:
        row = db.get(SessionModel, session_id)
        row.policy = {**row.policy, "raw_content_opt_in": opt_in}
    session_repository.append_events(session_id, [{"event_type": "feedback_instance_served", "payload": {
        "instance_id": instance_id,
        "content_ref": content_reference(store="sessions", key=session_id, field=f"feedback_instance_content.{instance_id}", body="Served private text"),
    }}], producer="session_lifecycle", on_insert=lambda db: retain_feedback_content(db, tenant_id="tenant_a", session_id=session_id,
        instance_id=instance_id, content={"text": "Served private text"}))
    before = _prior_event_rows(session_id)
    assert read_feedback_content(tenant_id="tenant_a", session_id=session_id, instance_id=instance_id) == (
        {"text": "Served private text"} if opt_in else None)
    if opt_in:
        with SessionLocal.begin() as db:
            retain_feedback_content(db, tenant_id='tenant_a', session_id=session_id,
                instance_id='moves-content', content={'version': 'moves_content_v1', 'scoring_evidence': {}})
        _expire_session(session_id)
        response = client.post("/v1/admin/policies/purge-expired", headers=admin_headers, json={})
        assert response.status_code == 200, response.text
        assert response.json()["proof"][0]["feedback_instances_purged"] == 1
        assert _prior_event_rows(session_id)[:len(before)] == before
        assert response.json()["proof"][0]["post_purge_verified"] is True
        assert read_feedback_content(tenant_id="tenant_a", session_id=session_id, instance_id=instance_id) is None
        assert read_feedback_content(tenant_id='tenant_a', session_id=session_id, instance_id='moves-content') is None
        from fastapi import HTTPException
        from app.services.feedback_instances import first_served_feedback
        with pytest.raises(HTTPException) as missing:
            first_served_feedback(tenant_id="tenant_a", session_id=session_id)
        assert missing.value.status_code == 410


@pytest.mark.parametrize('content_version', ['moves_content_v1', 'moves_content_v2'])
def test_moves_only_content_is_purged_with_one_count_and_a_receipt(client, admin_headers, monkeypatch, content_version):
    from app.services import raw_content_purge
    from app.repositories.feedback_content import retain_feedback_content
    from app.services.raw_content_retention import read_feedback_content
    family_id = _bootstrap_published_task_family(client, admin_headers)
    response = client.post('/v1/sessions', headers=admin_headers, json=dict(task_family_id=family_id,
        candidate_id='candidate_1', policy=dict(raw_content_opt_in=True, retention_ttl_days=1)))
    assert response.status_code == 201
    sid = response.json()['id']
    with SessionLocal.begin() as db:
        retain_feedback_content(db, tenant_id='tenant_a', session_id=sid, instance_id='moves-content',
            content={'version': content_version, 'scoring_evidence': {}})
    _expire_session(sid)
    purge = raw_content_purge.purge_feedback_content
    calls = []
    def observed(db, **kwargs):
        calls.append(kwargs)
        return purge(db, **kwargs)
    monkeypatch.setattr(raw_content_purge, 'purge_feedback_content', observed)
    response = client.post('/v1/admin/policies/purge-expired', headers=admin_headers, json={'dry_run': True})
    assert response.status_code == 200, response.text
    assert response.json()['purged_sessions'] == 1
    calls.clear()
    response = client.post('/v1/admin/policies/purge-expired', headers=admin_headers, json={})
    assert response.status_code == 200, response.text
    assert not calls[0].get('dry_run', False)
    assert response.json()['purged_sessions'] == 1
    assert response.json()['proof'][0]['feedback_instances_purged'] == 0
    assert read_feedback_content(tenant_id='tenant_a', session_id=sid, instance_id='moves-content') is None
    assert any(row['event_type']=='raw_content_purged' for row in _prior_event_rows(sid))
