import json

import pytest

from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _post_message,
    _session,
)


@pytest.mark.parametrize("tampering", ["missing_question_id", "unknown_selected_option_id"])
def test_assistant_turn_malformed_linked_answer_keeps_own_error_code(client, candidate_headers, monkeypatch, tampering):
    session_id = _session()
    request_id = _post_message(client, candidate_headers, session_id, "REQUEST_MARKER")
    metadata = {"interaction_type": "question_answer"}
    if tampering == "unknown_selected_option_id":
        question = workspace_service.append_message(
            session_id=session_id, role="assistant", body="Which source?", created_by_actor="assistant",
            metadata={"interaction_type": "question", "question": {
                "prompt": "Which source?",
                "options": [{"id": "one", "label": "Source one"}, {"id": "two", "label": "Source two"}],
                "allow_free_text": False,
            }},
        )
        metadata.update(question_message_id=question["message_id"], selected_option_id="unknown", free_text=None)
    stored = store.candidate_workspace_messages[request_id]
    store.candidate_workspace_messages[request_id] = {
        **stored, "metadata": metadata,
    }

    def no_provider(**kwargs):
        pytest.fail("malformed request reached the provider")

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", no_provider)
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
        json={"request_message_id": request_id},
    )
    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_state_malformed"
    events = [e for e in session_repository.list_events(session_id) if e["event_type"].startswith("assistant_turn_")]
    assert [e["event_type"] for e in events] == ["assistant_turn_started", "assistant_turn_failed"]
    assert events[-1]["payload"]["error_code"] == "assistant_turn_state_malformed"


@pytest.mark.parametrize("selected_option_id, body, rendered_answer", [
    ("award", "Award terms", "Award terms (Review the revised award.)"),
    (None, "Read my notes first.\nThen compare both.", "Read my notes first.\nThen compare both."),
])
def test_assistant_turn_keeps_question_context_for_linked_answer_without_raw_history(
    client,
    candidate_headers,
    monkeypatch,
    selected_option_id,
    body,
    rendered_answer,
):
    session_id = _session(raw_content_opt_in=False)
    question = workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="Which source should I review first?",
        created_by_actor="ai_assistant",
        metadata={
            "interaction_type": "question",
            "question": {
                "prompt": "Which source should I review first?",
                "options": [
                    {"id": "original", "label": "Award terms", "description": "Review the original award."},
                    {"id": "award", "label": "Award terms", "description": "Review the revised award."},
                    {"id": "intake", "label": "Intake note"},
                ],
                "allow_free_text": True,
            },
        },
    )
    metadata = {
        "interaction_type": "question_answer",
        "question_message_id": question["message_id"],
        "selected_option_id": selected_option_id,
        "free_text": body if selected_option_id is None else None,
    }
    answer = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={
            "body": body,
            "metadata": metadata,
        },
    )
    assert answer.status_code == 201
    assert answer.json()["body"] == body
    assert answer.json()["metadata"] == metadata
    captured: dict = {}

    def assistant_completion(**kwargs):
        captured.update(kwargs)
        return {
            "choices": [
                {
                    "message": {
                        "content": "I will review the award terms first."
                    }
                }
            ]
        }

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": answer.json()["message_id"]},
    )

    assert response.status_code == 201
    provider_prompt = captured["messages"][0]["content"]
    assert (
        "Agent question: Which source should I review first?\n"
        "Options offered: Award terms (Review the original award.); "
        "Award terms (Review the revised award.); Intake note\n"
        f"Candidate answer: {rendered_answer}\n"
        "Treat this as the candidate's linked answer, not as a standalone edit instruction."
    ) in provider_prompt
    stored = workspace_service.get_message(answer.json()["message_id"])
    assert stored["body"] == body
    assert stored["metadata"] == metadata
    assert next(message for message in workspace_service.list_messages(session_id)
                if message["message_id"] == stored["message_id"]) == stored


def test_assistant_turn_rejects_tampered_question_metadata_on_replay(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Help me choose.",
    )

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_question_tamper",
                                "type": "function",
                                "function": {
                                    "name": "question",
                                    "arguments": json.dumps(
                                        {
                                            "prompt": "Which source?",
                                            "options": [
                                                {"id": "one", "label": "Source one"},
                                                {"id": "two", "label": "Source two"},
                                            ],
                                            "allow_free_text": False,
                                        }
                                    ),
                                },
                            }
                        ],
                    }
                }
            ]
        },
    )
    invalidate_tenant_provider_cache("tenant_a")
    first = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    assert first.status_code == 201
    message = first.json()["message"]
    stored = store.candidate_workspace_messages[message["message_id"]]
    store.candidate_workspace_messages[message["message_id"]] = {
        **stored,
        "metadata": {
            **stored["metadata"],
            "question": {
                **stored["metadata"]["question"],
                "prompt": "Tampered prompt",
            },
        },
    }

    replay = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert replay.status_code == 409
    assert replay.json()["error_code"] == "assistant_turn_state_malformed"
