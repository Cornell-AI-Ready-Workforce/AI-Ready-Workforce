from uuid import UUID

import pytest

from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _post_message,
    _record_assistant_turn,
    _retry_turn_id,
    _session,
)


def test_assistant_turn_retry_cancel_rejects_non_failed_turn_like_turn_post(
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
    completed_turn_id = "completed-turn-not-eligible-for-retry"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=completed_turn_id,
        terminal_event_type="assistant_turn_completed",
    )
    payload = {
        "request_message_id": request_message_id,
        "retry_of_assistant_turn_id": completed_turn_id,
    }

    turn_response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json=payload,
    )
    cancel_response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json=payload,
    )

    assert cancel_response.status_code == turn_response.status_code == 409
    assert (
        cancel_response.json()["error_code"]
        == turn_response.json()["error_code"]
        == "assistant_turn_retry_not_failed"
    )


def test_assistant_turn_retry_cancel_rejects_wrong_request_message_like_turn_post(
    client,
    candidate_headers,
):
    session_id = _session()
    original_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What source should I check?",
    )
    other_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What should I change?",
    )
    failed_turn_id = "failed-turn-for-other-request-message"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=original_message_id,
        turn_id=failed_turn_id,
        terminal_event_type="assistant_turn_failed",
    )
    payload = {
        "request_message_id": other_message_id,
        "retry_of_assistant_turn_id": failed_turn_id,
    }

    turn_response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json=payload,
    )
    cancel_response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json=payload,
    )

    assert cancel_response.status_code == turn_response.status_code == 409
    assert (
        cancel_response.json()["error_code"]
        == turn_response.json()["error_code"]
        == "assistant_turn_retry_mismatch"
    )
    assert not any(
        event["event_type"] == "assistant_turn_cancelled"
        for event in session_repository.list_events(UUID(session_id))
    )


def test_assistant_turn_retry_cancel_rejects_wrong_candidate_like_turn_post(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What source should I check?",
    )
    failed_turn_id = "failed-turn-for-other-candidate"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=failed_turn_id,
        terminal_event_type="assistant_turn_failed",
        candidate_id="candidate_2",
    )
    payload = {
        "request_message_id": request_message_id,
        "retry_of_assistant_turn_id": failed_turn_id,
    }

    turn_response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json=payload,
    )
    cancel_response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json=payload,
    )

    assert cancel_response.status_code == turn_response.status_code == 409
    assert (
        cancel_response.json()["error_code"]
        == turn_response.json()["error_code"]
        == "assistant_turn_retry_mismatch"
    )
    assert not any(
        event["event_type"] == "assistant_turn_cancelled"
        for event in session_repository.list_events(UUID(session_id))
    )


def test_assistant_turn_retry_cancel_rejects_cross_session_turn_like_turn_post(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What source should I check?",
    )
    other_session_id = _session()
    other_message_id = _post_message(
        client,
        candidate_headers,
        other_session_id,
        "Check this other session.",
    )
    cross_session_turn_id = "failed-turn-from-other-session"
    _record_assistant_turn(
        session_id=other_session_id,
        request_message_id=other_message_id,
        turn_id=cross_session_turn_id,
        terminal_event_type="assistant_turn_failed",
    )
    payload = {
        "request_message_id": request_message_id,
        "retry_of_assistant_turn_id": cross_session_turn_id,
    }

    turn_response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json=payload,
    )
    cancel_response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json=payload,
    )

    assert cancel_response.status_code == turn_response.status_code == 409
    assert (
        cancel_response.json()["error_code"]
        == turn_response.json()["error_code"]
        == "assistant_turn_retry_not_found"
    )
    assert not any(
        event["event_type"] == "assistant_turn_cancelled"
        for scoped_session_id in (session_id, other_session_id)
        for event in session_repository.list_events(UUID(scoped_session_id))
    )


@pytest.mark.parametrize(
    ("terminal_event_type", "expected_status", "expected_marker_stage"),
    (
        (None, "cancelled", "endpoint"),
        ("assistant_turn_completed", "already_finished", None),
    ),
)
def test_assistant_turn_cancel_targets_started_retry(
    client,
    candidate_headers,
    terminal_event_type,
    expected_status,
    expected_marker_stage,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Draft the kickoff note.",
    )
    failed_turn_id = f"failed-turn-before-{expected_status}"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=failed_turn_id,
        terminal_event_type="assistant_turn_failed",
    )
    retry_turn_id = _retry_turn_id(
        session_id,
        request_message_id,
        failed_turn_id,
    )
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=retry_turn_id,
        terminal_event_type=terminal_event_type,
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json={
            "request_message_id": request_message_id,
            "retry_of_assistant_turn_id": failed_turn_id,
        },
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "turn_id": retry_turn_id,
        "status": expected_status,
    }
    markers = [
        event
        for event in session_repository.list_events(UUID(session_id))
        if event["event_type"] == "assistant_turn_cancelled"
    ]
    if expected_marker_stage is None:
        assert markers == []
    else:
        assert len(markers) == 1
        assert markers[0]["payload"]["assistant_turn_id"] == retry_turn_id
        assert markers[0]["payload"]["stage"] == expected_marker_stage


def test_assistant_turn_cancel_without_retry_field_keeps_original_turn_behavior(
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
    failed_turn_id = "failed-turn-before-unlinked-cancel"
    _record_assistant_turn(
        session_id=session_id,
        request_message_id=request_message_id,
        turn_id=failed_turn_id,
        terminal_event_type="assistant_turn_failed",
    )
    retry_turn_id = _retry_turn_id(
        session_id,
        request_message_id,
        failed_turn_id,
    )
    session_repository.append_events(
        UUID(session_id),
        [
            {
                "event_type": "assistant_turn_retry_requested",
                "payload": {
                    "actor_type": "candidate",
                    "assistant_turn_id": retry_turn_id,
                    "candidate_id": "candidate_1",
                    "request_message_id": request_message_id,
                    "retry_of_assistant_turn_id": failed_turn_id,
                },
            }
        ],
        producer="assistant",
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn/cancel",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "turn_id": failed_turn_id,
        "status": "already_finished",
    }
    assert not any(
        event["event_type"] == "assistant_turn_cancelled"
        for event in session_repository.list_events(UUID(session_id))
    )
