from datetime import timedelta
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
