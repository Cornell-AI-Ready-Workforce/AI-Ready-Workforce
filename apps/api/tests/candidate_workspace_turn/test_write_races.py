import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _patch_arguments,
    _post_message,
    _session,
)


@pytest.mark.parametrize("race", ["submitted", "deadline", "stale"])
def test_assistant_turn_write_race_has_failed_receipt_and_no_changeset(
    client, candidate_headers, monkeypatch, race,
):
    from app.repositories import session_clock
    import app.services.candidate_workspace_tool_invocations as candidate_workspace_tool_invocations
    import app.services.candidate_workspace_turn.mutations as turn_mutations

    session_id = _session()
    artifact = _artifact(session_id)
    request_id = _post_message(client, candidate_headers, session_id, "Revise the email.")
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **kwargs: {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": "race-patch", "type": "function", "function": {
                "name": "patch", "arguments": json.dumps(_patch_arguments(
                    artifact, "After", summary="Revise email", rationale="Requested edit.",
                )),
            },
        }]}}]},
    )
    invalidate_tenant_provider_cache("tenant_a")
    complete = candidate_workspace_tool_invocations.complete_changeset_tool_invocation
    preserved_revision = artifact["latest_revision_id"]

    def racing_complete(*args, **kwargs):
        nonlocal preserved_revision
        if race == "submitted":
            session = session_repository.get_session(UUID(session_id))
            session.status = "submitted"
            session_repository.save_session(session)
        elif race == "deadline":
            row = store.sessions[session_id]
            row["policy"] = {**row["policy"], "time_limit_minutes": 1}
            store.sessions[session_id] = row
            started = datetime.now(timezone.utc)
            session_repository.append_events(session_id, [{
                "event_type": "session_started", "occurred_at": started,
                "payload": {"source": "preflight_accepted"},
            }], producer="session_lifecycle")
            monkeypatch.setattr(session_clock, "_now", lambda: started + timedelta(minutes=2))
        else:
            concurrent = workspace_service.append_revision(
                artifact_id=artifact["artifact_id"], base_revision_id=artifact["latest_revision_id"],
                content="Concurrent save", created_by_actor="candidate",
            )
            preserved_revision = concurrent["latest_revision_id"]
        return complete(*args, **kwargs)

    monkeypatch.setattr(turn_mutations, "complete_changeset_tool_invocation", racing_complete)
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
        json={"request_message_id": request_id},
    )
    expected = {
        "submitted": "candidate_workspace_mutation_closed",
        "deadline": "candidate_session_time_expired",
        "stale": "stale_base_revision",
    }[race]
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == expected
    assert workspace_service.get_artifact(artifact["artifact_id"])["latest_revision_id"] == preserved_revision
    assert list(store.candidate_workspace_change_sets.values()) == []
    events = session_repository.list_events(session_id)
    failed = [event for event in events if event["event_type"] == "assistant_turn_failed"]
    assert len(failed) == 1
    assert failed[0]["payload"]["error_code"] == expected
    assert not any(event["event_type"] == "assistant_turn_completed" for event in events)
    if race == "stale":
        receipt = next(item for item in workspace_service.conversation_items(
            session_id, tenant_id="tenant_a",
        )["items"] if item["kind"] == "assistant_failure")
        assert receipt["can_retry"] is True
