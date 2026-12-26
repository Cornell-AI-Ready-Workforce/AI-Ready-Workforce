from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, UUID, uuid5

from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _post_message,
    _session,
)


def test_stale_pending_shell_invocation_is_refused_when_shell_is_no_longer_offered(
    client,
    candidate_headers,
    monkeypatch,
):
    # Stored rows can hold a shell request, but no session offers shell. Resume must refuse the request.
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Build a small HTML review draft.",
    )
    turn_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-turn:{session_id}:{request_message_id}",
        )
    )
    invocation_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-tool:{turn_id}:0",
        )
    )
    stale_at = datetime.now(timezone.utc) - timedelta(minutes=9)
    store.candidate_workspace_tool_invocations[invocation_id] = {
        "invocation_id": invocation_id,
        "tenant_id": "tenant_a",
        "session_id": session_id,
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
        "step_index": 0,
        "provider_tool_call_id": "call_shell_stale",
        "tool_name": "shell",
        "arguments": {"command": "printf 'draft' > outputs/review.html"},
        "status": "requested",
        "result": None,
        "result_sha256": None,
        "error_code": None,
        "created_at": stale_at,
        "updated_at": stale_at,
        "completed_at": None,
    }
    base_payload = {
        "actor_type": "assistant",
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
    }
    session_repository.append_events(
        UUID(session_id),
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {**base_payload, "candidate_id": "candidate_1"},
                "occurred_at": stale_at,
                "producer_event_id": f"assistant-turn-start:{turn_id}",
            },
            {
                "event_type": "assistant_workspace_tool_requested",
                "payload": {
                    **base_payload,
                    "assistant_tool_invocation_id": invocation_id,
                    "provider_tool_call_id": "call_shell_stale",
                    "step_index": 0,
                    "tool_name": "shell",
                },
                "occurred_at": stale_at,
                "producer_event_id": (
                    f"assistant-turn-tool-requested:{turn_id}:0"
                ),
            },
        ],
        producer="assistant",
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("provider must not run for a refused stale turn")
        ),
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_state_malformed"
