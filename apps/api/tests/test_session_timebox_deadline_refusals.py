from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from app.repositories import session_clock
from app.repositories.runtime import session_repository
from app.services.candidate_workspace import workspace_service
from test_session_timebox import (
    _deadline,
    empty_slot as empty_slot,
    launched_workspace_session as launched_workspace_session,
)


def _revision_ids(session_id):
    return {
        artifact["artifact_id"]: [
            revision["revision_id"]
            for revision in workspace_service.list_revisions(artifact["artifact_id"])
        ]
        for artifact in workspace_service.list_artifacts(session_id)
    }


@pytest.mark.parametrize("seconds_after_deadline", [0, 1])
@pytest.mark.parametrize("mutation", ["revision", "revision_replay", "assistant"])
def test_empty_slot_refuses_working_mutations_at_deadline(
    client, launched_workspace_session, empty_slot, monkeypatch,
    seconds_after_deadline, mutation,
):
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]
    artifact = next(
        artifact for artifact in workspace_service.list_artifacts(session_id)
        if artifact["status"] == "active" and artifact["artifact_type"] == "md"
    )
    revision_url = f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions"
    revision_body = {
        "base_revision_id": artifact["latest_revision_id"],
        "base_content_hash": artifact["latest_revision"]["content_hash"],
        "content": "This edit must not be saved after the deadline.",
        "client_save_id": str(uuid4()),
    }
    if mutation == "revision_replay":
        saved = client.post(revision_url, headers=headers, json=revision_body)
        assert saved.status_code == 201, saved.text
    message = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=headers, json={"body": "Review the saved draft."},
    )
    assert message.status_code == 201, message.text
    deadline = _deadline(client, launched_workspace_session)
    revisions_before = _revision_ids(session_id)
    events_before = session_repository.list_events(session_id)
    monkeypatch.setattr(
        session_clock, "_now", lambda: deadline + timedelta(seconds=seconds_after_deadline),
    )

    if mutation in {"revision", "revision_replay"}:
        response = client.post(revision_url, headers=headers, json=revision_body)
    else:
        response = client.post(
            f"/v1/sessions/{session_id}/workspace/assistant/turn",
            headers=headers, json={"request_message_id": message.json()["message_id"]},
        )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "candidate_session_time_expired"
    assert _revision_ids(session_id) == revisions_before
    assert session_repository.list_events(session_id) == events_before


def test_candidate_payload_exposes_deadline_and_running_state(
    client, launched_workspace_session, monkeypatch
) -> None:
    session_id = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]
    deadline = _deadline(client, launched_workspace_session)

    monkeypatch.setattr(
        session_clock, "_now", lambda: deadline - timedelta(seconds=1)
    )
    read = client.get(f"/v1/sessions/{session_id}", headers=headers)

    assert read.status_code == 200, read.text
    assert datetime.fromisoformat(read.json()["timebox_deadline_at"]) == deadline
    assert read.json()["timebox_state"] == "running"
    assert read.json()["timebox_remaining_seconds"] == 1


def test_paused_workspace_rejects_writes_and_keeps_reads_quiet(client, launched_workspace_session, admin_headers):
    key = launched_workspace_session["session_id"]
    headers = launched_workspace_session["headers"]
    base = f"/v1/sessions/{key}"
    deadline = _deadline(client, launched_workspace_session)
    artifact = workspace_service.list_artifacts(key)[0]
    path = f"/workspace/artifacts/{artifact['artifact_id']}"
    session_repository.append_events(key, [{
        "event_type": "session_timebox_paused", "occurred_at": deadline - timedelta(seconds=95),
    }], producer="session_lifecycle")
    before = session_repository.list_events(key)
    for suffix in ("", "/workspace/progress"):
        body = client.get(base + suffix, headers=headers).json()
        assert body["timebox_state"] == "paused"
        assert body["timebox_remaining_seconds"] == 95
        assert body["timebox_deadline_at"] is None
        assert client.get(base + suffix, headers=admin_headers).json()["timebox_state"] != "paused"
    assert body["time_remaining_minutes"] == 2
    assert client.get(base + path, headers=headers).status_code == 200
    for suffix, payload in (
        ("/events", {"events": [{"event_type": "cowork_tour_terminated", "payload": {"reason": "skipped"}}]}),
        ("/workspace/messages", {"body": "Pending draft"}),
        ("/assistant/message", {"message": "Pending request"}),
        ("/assistant/feedback", {"helpful": True}),
        ("/deliverables", {"content_markdown": "Pending draft"}),
        ("/workspace/assistant/turn", {"request_message_id": str(uuid4())}),
        (path + "/views", {"revision_id": artifact["latest_revision_id"], "view_mode": "preview"}),
        (path + "/revisions", {"base_revision_id": artifact["latest_revision_id"],
                               "base_content_hash": artifact["latest_revision"]["content_hash"],
                               "content": "Pending draft", "client_save_id": str(uuid4())}),
        ("/submit", {"final_response": "Pending draft"}),
    ):
        response = client.post(base + suffix, headers=headers, json=payload)
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == (
            "candidate_session_submit_paused" if suffix == "/submit" else "candidate_session_paused"
        )
    appeal = client.post("/v1/appeals", headers=headers, json={"session_id": key, "reason": "Test"})
    oral = client.post(base + "/oral-responses", headers=headers, data={"clip_type": "test", "duration_ms": 1},
                       files={"file": ("audio.webm", b"test", "audio/webm")})
    selection = client.put(base + "/workspace/deliverables/action_plan/selection", headers=headers,
                           json={"artifact_id": artifact["artifact_id"]})
    for write in (appeal, oral, selection):
        assert write.status_code == 409, write.text
        assert write.json()["detail"] == "candidate_session_paused"
    run_id = session_repository.get_session(key).policy["assessment_run_id"]
    csv = client.get(f"/v1/assessment-runs/{run_id}/events.csv", headers=admin_headers)
    assert csv.status_code == 200
    assert "session_timebox_paused" not in csv.text
    events = client.get(base + "/events?event_type=session_timebox_paused", headers=admin_headers)
    assert events.json()["total"] == 0
    assert before == session_repository.list_events(key)
