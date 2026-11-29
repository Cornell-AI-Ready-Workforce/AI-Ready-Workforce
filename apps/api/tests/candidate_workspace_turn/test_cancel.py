from uuid import NAMESPACE_URL, UUID, uuid5

import pytest

from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _post_message,
    _record_assistant_turn,
    _session,
)


def test_assistant_turn_cancel_marks_active_turn(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    turn_id = "turn-to-cancel"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=turn_id,
        terminal_event_type=None,
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"turn_id": turn_id, "status": "cancelled"}
    cancelled = [
        event
        for event in session_repository.list_events(UUID(session_id))
        if event["event_type"] == "assistant_turn_cancelled"
    ]
    assert len(cancelled) == 1
    assert cancelled[0]["payload"]["assistant_turn_id"] == turn_id
    assert cancelled[0]["payload"]["request_message_id"] == request_message_id
    assert cancelled[0]["payload"]["stage"] == "endpoint"
    assert cancelled[0]["payload"]["cancelled_at"]


def test_assistant_turn_cancel_is_idempotent(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    turn_id = "turn-to-cancel-twice"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=turn_id,
        terminal_event_type=None,
    )
    url = f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel"
    payload = {"request_message_id": request_message_id}

    first = client.post(url, headers=candidate_headers, json=payload)
    second = client.post(url, headers=candidate_headers, json=payload)

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() == {
        "turn_id": turn_id,
        "status": "cancelled",
    }
    assert sum(
        event["event_type"] == "assistant_turn_cancelled"
        for event in session_repository.list_events(UUID(session_id))
    ) == 1


@pytest.mark.parametrize(
    "terminal_event_type",
    ("assistant_turn_completed", "assistant_turn_failed"),
)
def test_assistant_turn_cancel_reports_terminal_turn_as_already_finished(
    client,
    candidate_headers,
    terminal_event_type,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    turn_id = "turn-already-completed"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=turn_id,
        terminal_event_type=terminal_event_type,
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "turn_id": turn_id,
        "status": "already_finished",
    }
    assert not any(
        event["event_type"] == "assistant_turn_cancelled"
        for event in session_repository.list_events(UUID(session_id))
    )


def test_assistant_turn_cancel_rejects_unknown_message(
    client,
    candidate_headers,
):
    session_id = _session()

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json={"request_message_id": "missing-message"},
    )

    assert response.status_code == 404
    assert response.json()["error_code"] == "request_message_not_found"


def test_assistant_turn_cancel_marks_pre_start_turn(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    turn_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-turn:{session_id}:{request_message_id}",
        )
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"turn_id": turn_id, "status": "cancelled"}
    cancelled = [
        event
        for event in session_repository.list_events(UUID(session_id))
        if event["event_type"] == "assistant_turn_cancelled"
    ]
    assert len(cancelled) == 1
    assert cancelled[0]["payload"]["assistant_turn_id"] == turn_id
    assert cancelled[0]["payload"]["request_message_id"] == request_message_id
    assert cancelled[0]["payload"]["stage"] == "pre_start"
