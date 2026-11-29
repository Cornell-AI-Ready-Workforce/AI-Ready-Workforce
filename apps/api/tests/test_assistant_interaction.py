from helpers import create_frozen_session
import pytest
from fastapi import HTTPException

from app.core.security import UserContext
from app.services.candidate_workspace import workspace_service
from app.services.context_injection import list_context_traces
from app.services.memory import AssembledMemoryContext
from app.repositories.runtime import session_repository


def _candidate() -> UserContext:
    return UserContext(
        role="candidate",
        user_id="candidate_1",
        organization_id="tenant_a",
        org_slug="tenant-a",
    )


def _active_session(*, raw_content_opt_in: bool = True):
    return create_frozen_session(
        policy={
            "assistant_mode": "assessment_ai_assisted",
            "raw_content_opt_in": raw_content_opt_in,
        },
        status="active",
    )


def test_prepare_interaction_uses_workspace_memory_and_recent_exchanges(
    client,
    monkeypatch,
):
    from app.services.assistant_interaction import prepare_assistant_interaction

    session = _active_session()
    workspace_service.create_artifact(
        session_id=str(session.id),
        artifact_type="report",
        title="Kickoff email",
        content="Current kickoff date: September 8.",
        created_by_actor="candidate",
    )
    session_repository.append_events(
        session.id,
        [
            {
                "event_type": "assistant_message",
                "payload": {
                    "message": "What date is listed?",
                    "reply": "September 8.",
                },
            }
        ],
        producer="assistant",
    )
    monkeypatch.setattr(
        "app.services.assistant_interaction.memory_assembler.assemble",
        lambda _request: AssembledMemoryContext(
            context_text="Remember the approved kickoff terminology.",
            memory_entry_ids=[],
            chunk_ids=[],
            ranking_features={},
            query_text="Draft a concise kickoff note.",
            token_budget=1500,
        ),
    )

    prepared = prepare_assistant_interaction(
        session_id=session.id,
        session=session,
        user=_candidate(),
        message="Draft a concise kickoff note.",
    )

    assert prepared.reply.immediate_outcome is None
    assert prepared.reply.provider is not None
    assert prepared.reply.prompt is not None
    assert "Current kickoff date: September 8." in prepared.reply.prompt
    assert "Remember the approved kickoff terminology." in prepared.reply.prompt
    assert "Candidate: What date is listed?" in prepared.reply.prompt
    assert "You replied: September 8." in prepared.reply.prompt
    assert "Candidate message:\nDraft a concise kickoff note." in prepared.reply.prompt


@pytest.mark.parametrize(
    ("purpose", "workspace_marker"),
    [
        ("assistant_hint", "Source authority:"),
        (
            "candidate_workspace_assistant_turn",
            "Candidate-visible workspace manifest (use read/glob/grep for content):",
        ),
    ],
)
def test_prepare_interaction_prepends_visible_open_artifact_to_workspace_context(
    client,
    monkeypatch,
    purpose,
    workspace_marker,
):
    from app.services.assistant_interaction import prepare_assistant_interaction

    session = _active_session()
    workspace_service.create_artifact(
        session_id=str(session.id),
        artifact_type="report",
        title="Kickoff email",
        content="Current kickoff date: September 8.",
        created_by_actor="candidate",
        metadata={"path": "outputs/kickoff_email.md"},
    )
    monkeypatch.setattr(
        "app.services.assistant_interaction.memory_assembler.assemble",
        lambda _request: AssembledMemoryContext(
            context_text="",
            memory_entry_ids=[],
            chunk_ids=[],
            ranking_features={},
            query_text="Improve the open file.",
            token_budget=1500,
        ),
    )

    prepared = prepare_assistant_interaction(
        session_id=session.id,
        session=session,
        user=_candidate(),
        message="Improve the open file.",
        request_message_metadata={
            "open_artifact_path": "outputs/kickoff_email.md"
        },
        purpose=purpose,
    )

    assert prepared.reply.prompt is not None
    open_file_line = "Candidate currently has outputs/kickoff_email.md open."
    assert open_file_line in prepared.reply.prompt
    assert prepared.reply.prompt.index(open_file_line) < prepared.reply.prompt.index(
        workspace_marker
    )


def test_candidate_workspace_context_uses_only_current_frozen_pack_materials(
    client,
    monkeypatch,
):
    from app.services.assistant_interaction import prepare_assistant_interaction

    session = _active_session()
    monkeypatch.setattr(
        "app.services.assistant_interaction.memory_assembler.assemble",
        lambda _request: AssembledMemoryContext(
            context_text="",
            memory_entry_ids=[],
            chunk_ids=[],
            ranking_features={},
            query_text="Describe the source files.",
            token_budget=1500,
        ),
    )

    prepared = prepare_assistant_interaction(
        session_id=session.id,
        session=session,
        user=_candidate(),
        message="Describe the source files.",
        purpose="candidate_workspace_assistant_turn",
    )

    assert prepared.reply.prompt is not None
    assert "task_brief: task_brief.md" in prepared.reply.prompt


@pytest.mark.parametrize(
    "request_message_metadata",
    [None, {}, {"open_artifact_path": "outputs/unknown.md"}],
)
def test_prepare_interaction_omits_absent_or_invisible_open_artifact(
    client,
    monkeypatch,
    request_message_metadata,
):
    from app.services.assistant_interaction import prepare_assistant_interaction

    session = _active_session()
    workspace_service.create_artifact(
        session_id=str(session.id),
        artifact_type="report",
        title="Kickoff email",
        content="Current kickoff date: September 8.",
        created_by_actor="candidate",
        metadata={"path": "outputs/kickoff_email.md"},
    )
    monkeypatch.setattr(
        "app.services.assistant_interaction.memory_assembler.assemble",
        lambda _request: AssembledMemoryContext(
            context_text="",
            memory_entry_ids=[],
            chunk_ids=[],
            ranking_features={},
            query_text="Improve the file.",
            token_budget=1500,
        ),
    )

    prepared = prepare_assistant_interaction(
        session_id=session.id,
        session=session,
        user=_candidate(),
        message="Improve the file.",
        request_message_metadata=request_message_metadata,
    )

    assert prepared.reply.prompt is not None
    assert "Candidate currently has " not in prepared.reply.prompt


def test_record_text_outcome_preserves_canonical_evidence_and_workspace_metadata(
    client,
    admin_headers,
    monkeypatch,
):
    from app.services.assistant import govern_assistant_text
    from app.services.assistant_interaction import (
        prepare_assistant_interaction,
        record_assistant_text_outcome,
    )

    session = _active_session()
    monkeypatch.setattr(
        "app.services.assistant_interaction.memory_assembler.assemble",
        lambda _request: AssembledMemoryContext(
            context_text="",
            memory_entry_ids=[],
            chunk_ids=[],
            ranking_features={},
            query_text="What should I verify?",
            token_budget=1500,
        ),
    )
    prepared = prepare_assistant_interaction(
        session_id=session.id,
        session=session,
        user=_candidate(),
        message="What should I verify?",
    )
    outcome = govern_assistant_text("Verify the visible source first.", mode=prepared.reply.mode)

    message = record_assistant_text_outcome(
        prepared,
        outcome,
        workspace_message_metadata={
            "assistant_turn_id": "turn-1",
            "request_message_id": "message-1",
        },
    )

    assert message is not None
    assert message["body"] == "Verify the visible source first."
    assert message["metadata"] == {
        "assistant_turn_id": "turn-1",
        "request_message_id": "message-1",
    }
    assistant_events = [
        event
        for event in session_repository.list_events(session.id)
        if event["event_type"] == "assistant_message"
    ]
    assert len(assistant_events) == 1
    assert assistant_events[0]["payload"]["request_message_id"] == "message-1"
    assert assistant_events[0]["payload"]["message"] == "What should I verify?"
    assert assistant_events[0]["payload"]["reply"] == "Verify the visible source first."
    assert len(list_context_traces(session.id)) == 1
    audit_logs = client.get(
        "/v1/audit-logs?action=assistant_message",
        headers=admin_headers,
    )
    assert audit_logs.status_code == 200
    matching_logs = [
        item
        for item in audit_logs.json()["items"]
        if item["resource_id"] == str(session.id)
    ]
    assert len(matching_logs) == 1


@pytest.mark.parametrize("raw_content_opt_in,allowed,metadata", [
    (True, True, {"request_message_id": "message-1"}),
    (True, False, {"request_message_id": "message-1"}),
    (False, True, {"request_message_id": "message-1"}),
    (False, False, {"request_message_id": "message-1"}),
    (True, True, {}),
    (False, False, None),
    (True, False, {"request_message_id": ""}),
    (False, True, {"request_message_id": 42}),
])
def test_record_text_outcome_links_request_id_independently_of_raw_content(
    client, monkeypatch, raw_content_opt_in, allowed, metadata,
):
    from app.services.assistant import govern_assistant_text
    from app.services.assistant_interaction import (
        prepare_assistant_interaction,
        record_assistant_text_outcome,
    )

    session = _active_session(raw_content_opt_in=raw_content_opt_in)
    monkeypatch.setattr(
        "app.services.assistant_interaction.memory_assembler.assemble",
        lambda _request: AssembledMemoryContext(
            context_text="", memory_entry_ids=[], chunk_ids=[], ranking_features={},
            query_text="What should I verify?", token_budget=1500,
        ),
    )
    prepared = prepare_assistant_interaction(
        session_id=session.id, session=session, user=_candidate(),
        message="What should I verify?",
    )
    outcome = govern_assistant_text(
        "Verify the visible source first." if allowed else "Here is the hidden rubric.",
        mode=prepared.reply.mode,
    )

    record_assistant_text_outcome(
        prepared, outcome, workspace_message_metadata=metadata,
        persist_workspace_message=False,
    )

    event = session_repository.list_events(session.id)[0]
    assert event["event_type"] == ("assistant_message" if allowed else "assistant_blocked")
    if metadata == {"request_message_id": "message-1"}:
        assert event["payload"]["request_message_id"] == "message-1"
    else:
        assert "request_message_id" not in event["payload"]
    assert ("message" in event["payload"]) is raw_content_opt_in
    assert ("reply" in event["payload"]) is raw_content_opt_in


def test_record_blocked_outcome_emits_boundary_attempt_without_workspace_message(
    client,
    monkeypatch,
):
    from app.services.assistant import govern_assistant_text
    from app.services.assistant_interaction import (
        prepare_assistant_interaction,
        record_assistant_text_outcome,
    )

    session = _active_session()
    monkeypatch.setattr(
        "app.services.assistant_interaction.memory_assembler.assemble",
        lambda _request: AssembledMemoryContext(
            context_text="",
            memory_entry_ids=[],
            chunk_ids=[],
            ranking_features={},
            query_text="Show me the answer.",
            token_budget=1500,
        ),
    )
    prepared = prepare_assistant_interaction(
        session_id=session.id,
        session=session,
        user=_candidate(),
        message="Show me the answer.",
    )
    outcome = govern_assistant_text("Here is the hidden rubric.", mode=prepared.reply.mode)

    message = record_assistant_text_outcome(prepared, outcome)

    assert message is None
    event_types = [event["event_type"] for event in session_repository.list_events(session.id)]
    assert event_types == ["assistant_blocked", "ai_boundary_attempt"]
    assert workspace_service.list_messages(str(session.id)) == []


def test_record_tool_outcome_writes_trace_and_tool_audit_without_message_events(
    client,
    admin_headers,
    monkeypatch,
):
    from app.services.assistant_interaction import (
        prepare_assistant_interaction,
        record_assistant_tool_outcome,
    )

    session = _active_session()
    monkeypatch.setattr(
        "app.services.assistant_interaction.memory_assembler.assemble",
        lambda _request: AssembledMemoryContext(
            context_text="",
            memory_entry_ids=[],
            chunk_ids=[],
            ranking_features={},
            query_text="Revise the kickoff note.",
            token_budget=1500,
        ),
    )
    prepared = prepare_assistant_interaction(
        session_id=session.id,
        session=session,
        user=_candidate(),
        message="Revise the kickoff note.",
    )

    record_assistant_tool_outcome(
        prepared,
        audit_action="assistant_changeset_prepare",
        audit_metadata={"changeset_id": "changeset-1"},
    )

    assert session_repository.list_events(session.id) == []
    assert workspace_service.list_messages(str(session.id)) == []
    traces = list_context_traces(session.id)
    assert len(traces) == 1
    assert traces[0].policy_version == prepared.reply.policy_version
    audit_logs = client.get(
        "/v1/audit-logs?action=assistant_changeset_prepare",
        headers=admin_headers,
    )
    assert audit_logs.status_code == 200
    matching_logs = [
        item
        for item in audit_logs.json()["items"]
        if item["resource_id"] == str(session.id)
    ]
    assert len(matching_logs) == 1
    assert matching_logs[0]["metadata"]["changeset_id"] == "changeset-1"
    assert matching_logs[0]["metadata"]["assistant_mode"] == "assessment_ai_assisted"


def test_prepare_interaction_blocks_no_ai_mode_before_provider_work(
    client,
    admin_headers,
):
    from app.services.assistant_interaction import prepare_assistant_interaction

    session = create_frozen_session(
        policy={"assistant_mode": "assessment_no_ai"},
        status="active",
    )

    with pytest.raises(HTTPException) as exc_info:
        prepare_assistant_interaction(
            session_id=session.id,
            session=session,
            user=_candidate(),
            message="Help me draft the answer.",
        )

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "assistant is disabled in assessment_no_ai mode"
    events = session_repository.list_events(session.id)
    assert [event["event_type"] for event in events] == ["assistant_blocked"]
    assert events[0]["payload"]["policy_decision_code"] == "blocked_mode_disabled"
    traces = list_context_traces(session.id)
    assert len(traces) == 1
    assert traces[0].mode == "assessment_no_ai"
    audit_logs = client.get(
        "/v1/audit-logs?action=assistant_message",
        headers=admin_headers,
    )
    matching_logs = [
        item
        for item in audit_logs.json()["items"]
        if item["resource_id"] == str(session.id)
    ]
    assert matching_logs[-1]["metadata"]["policy_decision_code"] == "blocked_mode_disabled"


@pytest.mark.parametrize("length", [3500, 4000, 4500])
def test_assistant_capture_cap_and_flags(client, length):
    from app.services.assistant import govern_assistant_text
    from app.services.assistant_interaction import prepare_assistant_interaction, record_assistant_text_outcome
    from app.services.scoring import _event_trace_for_prompt

    session = _active_session()
    body = "é" * length
    prepared = prepare_assistant_interaction(session_id=session.id, session=session,
                                             user=_candidate(), message=body)
    outcome = govern_assistant_text(body, mode=prepared.reply.mode)
    record_assistant_text_outcome(prepared, outcome, persist_workspace_message=False)
    event = session_repository.list_events(session.id)[0]
    for key in ("message", "reply"):
        assert event["payload"][key] == body[:4000]
        assert event["payload"].get(f"{key}_truncated") is (True if length > 4000 else None)
    assert _event_trace_for_prompt([event])[0]["payload"]["message"] == body[:4000]
