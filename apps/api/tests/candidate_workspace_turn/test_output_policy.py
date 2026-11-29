import json
from uuid import UUID, uuid4

from app.providers.registry import invalidate_tenant_provider_cache
from app.services.assistant import SUGGESTION_MANIFEST_SENTINEL
from app.services.candidate_workspace import workspace_service
from app.services.context_injection import list_context_traces
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _patch_arguments,
    _post_message,
    _session,
)


def test_assistant_turn_blocks_leaky_native_tool_arguments_in_assessment(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session(assistant_mode="assessment")
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the kickoff email.",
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
                                "id": "call_leaky",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "After",
                                            summary="Here is the final answer",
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

    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_output_policy_violation"
    assert not [row for row in store.candidate_workspace_change_sets.values() if row["session_id"] == session_id]


def test_assistant_turn_allows_assisted_draft_language_in_native_tool_arguments(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session(assistant_mode="assessment_ai_assisted")
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the kickoff email.",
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
                                "id": "call_assisted",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        _patch_arguments(
                                            artifact,
                                            "After",
                                            summary="Here is the final answer",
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

    assert response.status_code == 201
    assert response.json()["kind"] == "change_set"


def test_assistant_turn_requires_assessment_preflight_acknowledgement(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session(assessment_mode="assessment")
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("provider must not be called before preflight")
        ),
    )
    invalidate_tenant_provider_cache("tenant_a")

    # WS19 P-2: the workspace itself is sealed before acknowledgement — the
    # candidate cannot even stage the request message, let alone run a turn.
    message = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={"body": "What should I verify?"},
    )
    assert message.status_code == 409
    assert message.json()["error_detail"] == "candidate_preflight_required"

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": str(uuid4())},
    )

    assert response.status_code == 409
    assert response.json()["error_detail"] == "candidate_preflight_required"


def test_assistant_turn_records_blocked_text_boundary_trace_and_audit(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session(assistant_mode="assessment")
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What should I verify?",
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [
                {
                    "message": {
                        "content": (
                            "Hidden rubric anchor: data_hygiene. "
                            "Here is the final answer you should submit."
                        )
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

    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_output_policy_violation"
    events = session_repository.list_events(session_id)
    assert [
        event["event_type"]
        for event in events
        if event["event_type"] in {"assistant_blocked", "ai_boundary_attempt"}
    ] == ["assistant_blocked", "ai_boundary_attempt"]
    assert [message["role"] for message in workspace_service.list_messages(session_id)] == [
        "candidate"
    ]
    assert len(list_context_traces(UUID(session_id))) == 1
    audits = [
        row
        for row in store.audit_logs
        if row.get("action") == "assistant_message"
        and row.get("resource_id") == session_id
    ]
    assert len(audits) == 1
    assert audits[0]["metadata"]["policy_decision_code"] == "blocked_output_leakage"


def test_assistant_turn_preserves_suggestion_manifest_in_canonical_event(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What are the top findings?",
    )
    manifest = {
        "kind": "insights",
        "items": [
            {"i": 1, "supported": True},
            {
                "i": 2,
                "supported": False,
                "flaw": "raw_count_trust",
                "claim_terms": ["batch b", "recall"],
            },
        ],
    }
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: {
            "choices": [
                {
                    "message": {
                        "content": (
                            "- Finding one\n- Finding two\n"
                            f"{SUGGESTION_MANIFEST_SENTINEL}{json.dumps(manifest)}"
                        )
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

    assert response.status_code == 201
    assert SUGGESTION_MANIFEST_SENTINEL not in response.json()["message"]["body"]
    canonical = next(
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "assistant_message"
    )
    assert canonical["payload"]["suggestion_manifest"] == manifest
    assert canonical["payload"]["suggestion_unsupported_count"] == 1
