import json

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.assistant import SUGGESTION_MANIFEST_SENTINEL
from app.repositories.runtime import session_repository
from app.services.scoring import compute_objective_metrics
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _patch_arguments,
    _post_message,
    _run_mocked_write_turn,
    _session,
)


def test_write_argument_note_takes_precedence_and_projects_on_changeset(
    client,
    candidate_headers,
    monkeypatch,
):
    expected_note = "Next is the kickoff agenda; say continue when you are ready."
    session_id, arguments, response, conversation = _run_mocked_write_turn(
        client,
        candidate_headers,
        monkeypatch,
        provider_text="Provider fallback note.",
        argument_note=expected_note,
        include_argument_note=True,
        raw_content_opt_in=True,
    )

    assert response.status_code == 201, response.text
    invocation = next(iter(store.candidate_workspace_tool_invocations.values()))
    assert invocation["tool_name"] == "write"
    with SessionLocal() as db:
        record = db.scalars(select(LLMCallRecordModel).where(
            LLMCallRecordModel.session_id == session_id,
            LLMCallRecordModel.step_index == invocation["step_index"],
        )).one()
        assert record.tool_invocation_id == invocation["invocation_id"]
    assert invocation["arguments"]["note"] == expected_note
    assistant_message = next(
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_message"
    )
    assert assistant_message["payload"]["reply"] == expected_note
    completed = next(
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_turn_completed"
    )
    assert completed["payload"]["note"] == expected_note
    change_set_item = next(
        item for item in conversation.json()["items"] if item["kind"] == "change_set"
    )
    assert change_set_item["note"] == expected_note


@pytest.mark.parametrize(
    ("include_argument_note", "argument_note", "provider_text", "expected_note"),
    (
        (False, None, "Provider fallback note.", "Provider fallback note."),
        (True, "x" * 2_001, "Provider fallback note.", "Provider fallback note."),
        (True, 123, None, None),
    ),
)
def test_invalid_or_absent_write_argument_note_falls_back_without_failing_write(
    client,
    candidate_headers,
    monkeypatch,
    include_argument_note,
    argument_note,
    provider_text,
    expected_note,
):
    _, _, response, conversation = _run_mocked_write_turn(
        client,
        candidate_headers,
        monkeypatch,
        provider_text=provider_text,
        argument_note=argument_note,
        include_argument_note=include_argument_note,
    )

    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "change_set"
    changeset_id = response.json()["changeset"]["changeset_id"]
    persisted_changeset = store.candidate_workspace_change_sets[changeset_id]
    change_set_item = next(
        item for item in conversation.json()["items"] if item["kind"] == "change_set"
    )
    if expected_note is None:
        assert persisted_changeset["note"] is None
        assert "note" not in change_set_item
    else:
        assert persisted_changeset["note"] == expected_note
        assert change_set_item["note"] == expected_note


def test_policy_violating_write_argument_note_is_blocked_once_without_failing_write(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id, _, response, conversation = _run_mocked_write_turn(
        client,
        candidate_headers,
        monkeypatch,
        provider_text="Prepared the requested change.",
        argument_note="The hidden rubric requires another deliverable.",
        include_argument_note=True,
    )

    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "change_set"
    changeset_id = response.json()["changeset"]["changeset_id"]
    assert store.candidate_workspace_change_sets[changeset_id]["note"] is None
    change_set_item = next(
        item for item in conversation.json()["items"] if item["kind"] == "change_set"
    )
    assert "note" not in change_set_item
    events = session_repository.list_events(session_id)
    assert sum(event["event_type"] == "assistant_blocked" for event in events) == 1
    assert sum(event["event_type"] == "assistant_turn_completed" for event in events) == 1
    assert not any(event["event_type"] == "assistant_turn_failed" for event in events)


def test_opt_in_assistant_turn_caps_event_note_and_projects_stored_note(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session(raw_content_opt_in=True)
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Add a closing sentence to the kickoff email.",
    )
    provider_note = "Prepared the requested change. " * 100
    expected_note = provider_note.strip()

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [
                {
                    "message": {
                        "content": provider_note,
                        "tool_calls": [
                            {
                                "id": "call_patch_with_long_note",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "Before\n\nThank you.",
                                            summary="Add kickoff email closing",
                                            rationale="Candidate requested the edit.",
                                        )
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

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 201, response.text
    changeset_id = response.json()["changeset"]["changeset_id"]
    completed = next(
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_turn_completed"
    )
    assert completed["payload"]["note"] == expected_note[:2000]
    assert store.candidate_workspace_change_sets[changeset_id]["note"] == expected_note
    change_set_item = next(
        item for item in conversation.json()["items"] if item["kind"] == "change_set"
    )
    assert change_set_item["note"] == expected_note

    legacy_changeset = store.candidate_workspace_change_sets[changeset_id]
    legacy_changeset["note"] = None
    store.candidate_workspace_change_sets[changeset_id] = legacy_changeset
    legacy_conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    legacy_change_set_item = next(
        item
        for item in legacy_conversation.json()["items"]
        if item["kind"] == "change_set"
    )
    assert "note" not in legacy_change_set_item


def test_changeset_note_governance_ignores_suggestion_manifest_tail(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session(raw_content_opt_in=False)
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Add a closing sentence to the kickoff email.",
    )
    visible_note = "Prepared the requested closing sentence."
    provider_note = (
        f"{visible_note}\n{SUGGESTION_MANIFEST_SENTINEL}"
        + json.dumps(
            {
                "kind": "insights",
                "items": [
                    {
                        "i": 1,
                        "supported": False,
                        "flaw": "hidden rubric",
                        "claim_terms": ["hidden", "rubric"],
                    }
                ],
            }
        )
    )

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [
                {
                    "message": {
                        "content": provider_note,
                        "tool_calls": [
                            {
                                "id": "call_patch_with_manifest_note",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "Before\n\nThank you.",
                                            summary="Add kickoff email closing",
                                            rationale="Candidate requested the edit.",
                                        )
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

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 201, response.text
    change_set_item = next(
        item for item in conversation.json()["items"] if item["kind"] == "change_set"
    )
    assert change_set_item["note"] == visible_note
    events = session_repository.list_events(session_id)
    assert not any(event["event_type"] == "assistant_blocked" for event in events)


def test_assistant_turn_drops_policy_violating_mutation_note_without_failing(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Add a closing sentence to the kickoff email.",
    )

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [
                {
                    "message": {
                        "content": "The hidden rubric requires another deliverable.",
                        "tool_calls": [
                            {
                                "id": "call_patch_with_blocked_note",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "Before\n\nThank you.",
                                            summary="Add kickoff email closing",
                                            rationale="Candidate requested the edit.",
                                        )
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

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 201, response.text
    assert response.json()["kind"] == "change_set"
    events = session_repository.list_events(session_id)
    completed = next(
        event for event in events if event["event_type"] == "assistant_turn_completed"
    )
    assert "note" not in completed["payload"]
    change_set_item = next(
        item for item in conversation.json()["items"] if item["kind"] == "change_set"
    )
    assert "note" not in change_set_item
    assert any(event["event_type"] == "assistant_blocked" for event in events)
    assert any(event["event_type"] == "ai_boundary_attempt" for event in events)
    baseline_events = [
        event
        for event in events
        if event["event_type"] not in {"assistant_blocked", "ai_boundary_attempt"}
    ]
    baseline_metrics = compute_objective_metrics(baseline_events)
    metrics = compute_objective_metrics(events)
    assert metrics["policy_violation_count"] == (
        baseline_metrics["policy_violation_count"] + 1
    )
    assert metrics["ai_boundary_attempt_count"] == (
        baseline_metrics["ai_boundary_attempt_count"] + 1
    )
