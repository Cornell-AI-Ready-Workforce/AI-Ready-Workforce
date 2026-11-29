import json
from uuid import uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

from helpers import create_candidate_workspace_family, create_frozen_session
from workspace_helpers import complete_workspace_changeset, seed_legacy_workspace_changeset, set_legacy_changeset_status
from app.services.candidate_workspace_tool_invocations import CandidateWorkspaceToolInvocationError
from app.db.session import engine
from app.core.workspace_errors import (
    WorkspaceConflictError,
    WorkspaceError,
    WorkspacePermissionError,
)
from app.services.candidate_workspace import (
    artifact_path,
    workspace_service,
)
from app.content.candidate_workspace_identity import workspace_content_hash
from app.services.cowork_brief import (
    CoworkBriefError,
    compute_cowork_brief,
    compute_cowork_brief_from_snapshot,
)
from app.services.instrument_snapshot import build_instrument_snapshot
from app.repositories.runtime import (
    case_repository,
    session_repository,
    source_pack_repository,
)
from app.projections.stream import StreamSliceError
from app.repositories.store import store


def _session() -> str:
    session = create_frozen_session(
        policy={
            "raw_content_opt_in": True,
            "assistant_mode": "assessment_ai_assisted",
            "direct_edit_capability_version": "1.0",
        },
        status="active",
    )
    return str(session.id)


def _update_operation(artifact: dict, content: str, *, summary: str = "revise artifact") -> dict:
    return {
        "operation_type": "update_artifact",
        "target_artifact_id": artifact["artifact_id"],
        "target_artifact_type": artifact["artifact_type"],
        "base_revision_id": artifact["latest_revision_id"],
        "operation_payload": {"content": content, "metadata": {"source": "test"}},
        "before_preview": str(artifact["latest_revision"]["content"]),
        "after_preview": content,
        "summary": summary,
    }


def test_workspace_artifact_identity_uses_one_path_and_hash_contract():
    content = {"b": 2, "a": 1}

    assert workspace_content_hash(content) == workspace_content_hash({"a": 1, "b": 2})
    assert artifact_path(
        {
            "title": "fallback\\memo.md",
            "latest_revision": {"metadata": {}},
        }
    ) == "fallback/memo.md"
    assert artifact_path(
        {
            "title": "ignored.md",
            "latest_revision": {"metadata": {"path": "outputs\\memo.md"}},
        }
    ) == "outputs/memo.md"


def test_known_file_extensions_match_frontend_contract():
    from app.content.file_extensions import KNOWN_FILE_EXTENSIONS

    # The frontend test pins the same list on purpose.
    assert KNOWN_FILE_EXTENSIONS == {
        "md", "markdown", "txt", "csv", "tsv", "json", "html", "htm",
        "xml", "yaml", "yml", "xlsx", "xls", "pdf", "docx", "doc",
        "pptx", "ppt", "png", "jpg", "jpeg", "gif", "svg",
    }


@pytest.mark.parametrize(
    "artifact_type,path,created_by_actor,expected_format",
    [
        ("report", "outputs/plan.md", "system", "md"),
        ("email", "outputs/Email to Dr. Lee", "assistant", "text"),
        ("document", "outputs/Plan v1.2", "assistant", "text"),
        ("note", "outputs/Session notes", "assistant", "text"),
    ],
)
def test_candidate_save_is_atomic_attributed_and_idempotent(client, artifact_type, path, created_by_actor, expected_format):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type=artifact_type,
        title="Leadership brief",
        content="# V1",
        created_by_actor=created_by_actor,
        metadata={"path": path, "source": "seed"},
    )

    deadline_queries = []

    def capture_deadline_query(_conn, _cursor, statement, parameters, _context, _executemany):
        if "FROM event_logs" in statement and "ORDER BY event_logs.stream_position ASC" in statement:
            deadline_queries.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", capture_deadline_query)
    try:
        result = workspace_service.save_candidate_revision(
            tenant_id="tenant_a",
            session_id=session_id,
            candidate_id="candidate_1",
            artifact_id=artifact["artifact_id"],
            base_revision_id=artifact["latest_revision_id"],
            base_content_hash=artifact["latest_revision"]["content_hash"],
            content="# Candidate V2",
            client_save_id="18bb9a3a-ed49-4d39-a793-56b63a554ae8",
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture_deadline_query)
    assert len(deadline_queries) == 1
    statement, parameters = deadline_queries[0]
    assert "event_logs.event_type IN" in statement
    assert {value for key, value in parameters.items() if key.startswith("event_type_")} == {
        "session_started", "session_timebox_tour_deferred",
        "session_timebox_started", "cowork_tour_terminated",
    }

    latest = result["artifact"]["latest_revision"]
    assert latest["revision_id"] != artifact["latest_revision_id"]
    assert latest["revision_number"] == 2
    assert latest["parent_revision_id"] == artifact["latest_revision_id"]
    assert latest["content"] == "# Candidate V2"
    assert latest["created_by_actor"] == "candidate"
    assert latest["created_by_subject"] == "candidate_1"
    assert latest["creation_reason"] == "candidate_save"
    assert latest["created_from_changeset_id"] is None
    assert latest["metadata"] == {"path": path, "source": "seed"}
    assert workspace_service.session_progress(session_id) == []

    events = session_repository.list_events(session_id)
    assert events[-1]["event_type"] == "artifact_revision_saved"
    assert events[-1]["actor"] == "candidate"
    assert events[-1]["payload"]["candidate_subject"] == "candidate_1"
    assert events[-1]["payload"]["format"] == expected_format
    assert "content" not in events[-1]["payload"]
    assert "staled_changeset_ids" not in events[-1]["payload"]

    replay = workspace_service.save_candidate_revision(
        tenant_id="tenant_a",
        session_id=session_id,
        candidate_id="candidate_1",
        artifact_id=artifact["artifact_id"],
        base_revision_id=artifact["latest_revision"]["revision_id"],
        base_content_hash=artifact["latest_revision"]["content_hash"],
        content="# Candidate V2",
        client_save_id="18bb9a3a-ed49-4d39-a793-56b63a554ae8",
    )
    assert replay == result
    assert session_repository.list_events(session_id) == events

    with pytest.raises(WorkspaceConflictError, match="client_save_id_conflict"):
        workspace_service.save_candidate_revision(
            tenant_id="tenant_a",
            session_id=session_id,
            candidate_id="candidate_1",
            artifact_id=artifact["artifact_id"],
            base_revision_id=artifact["latest_revision"]["revision_id"],
            base_content_hash="f" * 64,
            content="# Candidate V2",
            client_save_id="18bb9a3a-ed49-4d39-a793-56b63a554ae8",
        )




def test_candidate_save_rejects_stale_base_without_writing(client):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Leadership brief",
        content="# V1",
        created_by_actor="system",
    )
    workspace_service.append_revision(
        artifact_id=artifact["artifact_id"],
        base_revision_id=artifact["latest_revision_id"],
        content="# V2",
        created_by_actor="assistant",
    )
    before_revisions = list(store.candidate_workspace_artifact_revisions.values())

    with pytest.raises(WorkspaceConflictError, match="stale_base_revision") as exc_info:
        workspace_service.save_candidate_revision(
            tenant_id="tenant_a",
            session_id=session_id,
            candidate_id="candidate_1",
            artifact_id=artifact["artifact_id"],
            base_revision_id=artifact["latest_revision_id"],
            base_content_hash=artifact["latest_revision"]["content_hash"],
            content="# Candidate draft",
            client_save_id="3f0046b0-4552-4453-88bc-9015689b2766",
        )

    assert exc_info.value.current_revision["content"] == "# V2"
    assert list(store.candidate_workspace_artifact_revisions.values()) == before_revisions


@pytest.mark.parametrize("name", ["notes.pdf", "notes. pdf "])
def test_candidate_save_rejects_unsupported_output_format(client, name):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="document",
        title=name,
        content="not a supported text editor body",
        created_by_actor="system",
        metadata={"path": f"outputs/{name}"},
    )

    with pytest.raises(WorkspacePermissionError, match="artifact_type_unsupported"):
        workspace_service.save_candidate_revision(
            tenant_id="tenant_a",
            session_id=session_id,
            candidate_id="candidate_1",
            artifact_id=artifact["artifact_id"],
            base_revision_id=artifact["latest_revision_id"],
            base_content_hash=artifact["latest_revision"]["content_hash"],
            content="candidate draft",
            client_save_id="6016dbec-dccf-41f9-8ab6-48e41312ca45",
        )


def test_candidate_save_rejects_session_without_frozen_direct_edit_capability(client):
    session_id = _session()
    session = session_repository.get_session(session_id)
    assert session is not None
    session_repository.save_session(
        session.model_copy(
            update={
                "policy": {
                    key: value
                    for key, value in session.policy.items()
                    if key != "direct_edit_capability_version"
                }
            }
        )
    )
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="markdown",
        title="Leadership brief.md",
        content="# V1",
        created_by_actor="system",
        metadata={"path": "outputs/leadership-brief.md"},
    )

    with pytest.raises(WorkspaceConflictError, match="direct_edit_not_available"):
        workspace_service.save_candidate_revision(
            tenant_id="tenant_a",
            session_id=session_id,
            candidate_id="candidate_1",
            artifact_id=artifact["artifact_id"],
            base_revision_id=artifact["latest_revision_id"],
            base_content_hash=artifact["latest_revision"]["content_hash"],
            content="# Candidate draft",
            client_save_id="420e72cc-785e-455e-89d7-0d3ce6a94186",
        )


def test_read_only_artifact_rejects_revision(client):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="generated_evidence",
        title="SQL result",
        content={"rows": [{"count": 3}]},
        created_by_actor="system",
        status="read_only",
    )

    with pytest.raises(WorkspacePermissionError, match="artifact_read_only"):
        workspace_service.append_revision(
            artifact_id=artifact["artifact_id"],
            base_revision_id=artifact["latest_revision_id"],
            content={"rows": [{"count": 4}]},
            created_by_actor="candidate",
        )


def test_changeset_rolls_back_prior_operation_when_second_operation_persistence_fails(client):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Existing memo",
        content="Before",
        created_by_actor="candidate",
    )
    staged = workspace_service.create_staged_output(
        session_id=session_id,
        output_type="analysis_note",
        content="AI prepared note",
        created_by_actor="ai_assistant",
    )
    changeset = dict(
        session_id=session_id,
        summary="Revise memo and promote note",
        rationale="Both operations must commit or roll back together.",
        operations=[
            _update_operation(artifact, "After"),
            {
                "operation_type": "promote_staged_output",
                "target_artifact_id": None,
                "target_artifact_type": "analysis_note",
                "base_revision_id": None,
                "operation_payload": {
                    "staged_output_id": staged["staged_output_id"],
                    "artifact_type": "analysis_note",
                    "title": "Promoted assistant note",
                },
                "before_preview": "",
                "after_preview": "AI prepared note",
                "summary": "Promote staged note",
            },
        ],
    )

    def fail_second_operation_persistence(
        _connection,
        _cursor,
        statement,
        _parameters,
        _context,
        _executemany,
    ):
        if statement.lstrip().startswith("UPDATE candidate_workspace_staged_outputs"):
            raise OperationalError(
                statement,
                _parameters,
                RuntimeError("injected_second_operation_persistence_failure"),
            )

    event.listen(engine, "before_cursor_execute", fail_second_operation_persistence)
    try:
        with pytest.raises(CandidateWorkspaceToolInvocationError, match="changeset_persistence_failed"):
            complete_workspace_changeset(**changeset)
    finally:
        event.remove(engine, "before_cursor_execute", fail_second_operation_persistence)

    reloaded_artifact = workspace_service.get_artifact(artifact["artifact_id"])
    assert reloaded_artifact["latest_revision_id"] == artifact["latest_revision_id"]
    assert reloaded_artifact["latest_revision"]["content"] == "Before"
    assert [item["revision_id"] for item in store.candidate_workspace_artifact_revisions.values()] == [
        artifact["latest_revision_id"]
    ]
    assert [item["artifact_id"] for item in workspace_service.list_artifacts(session_id)] == [
        artifact["artifact_id"]
    ]
    assert workspace_service.get_staged_output(staged["staged_output_id"])["status"] == "staged"
    assert not store.candidate_workspace_change_sets.values()
    assert session_repository.list_events(session_id) == []


def test_staged_output_promotes_in_the_effect_transaction(client):
    session_id = _session()
    staged = workspace_service.create_staged_output(
        session_id=session_id,
        output_type="report",
        content="AI prepared draft",
        created_by_actor="ai_assistant",
        metadata={"tool_run_id": "tool-1"},
    )

    assert workspace_service.list_artifacts(session_id) == []

    changeset = complete_workspace_changeset(
        session_id=session_id,
        summary="Promote staged memo",
        rationale="Candidate can inspect before accepting.",
        operations=[
            {
                "operation_type": "promote_staged_output",
                "target_artifact_id": None,
                "target_artifact_type": "report",
                "base_revision_id": None,
                "operation_payload": {
                    "staged_output_id": staged["staged_output_id"],
                    "artifact_type": "report",
                    "title": "AI prepared memo",
                    "metadata": {"promoted": True},
                },
                "before_preview": "",
                "after_preview": "AI prepared draft",
                "summary": "create memo from staged output",
            }
        ],
    )

    artifacts = workspace_service.list_artifacts(session_id)

    assert len(artifacts) == 1
    assert artifacts[0]["title"] == "AI prepared memo"
    assert artifacts[0]["latest_revision"]["content"] == "AI prepared draft"
    assert artifacts[0]["latest_revision"]["created_from_changeset_id"] == changeset["changeset_id"]


def test_changeset_preflights_all_operations_before_applying_any_write(client):
    session_id = _session()
    staged = workspace_service.create_staged_output(
        session_id=session_id,
        output_type="analysis_note",
        content={"finding": "verified"},
        created_by_actor="ai_assistant",
    )
    read_only = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="generated_evidence",
        title="Read-only SQL result",
        content={"rows": [{"count": 3}]},
        created_by_actor="system",
        status="read_only",
    )

    changeset = dict(
        session_id=session_id,
        summary="Promote note and mutate generated evidence",
        rationale="The second operation must block the whole batch.",
        operations=[
            {
                "operation_type": "promote_staged_output",
                "target_artifact_id": None,
                "target_artifact_type": "analysis_note",
                "base_revision_id": None,
                "operation_payload": {
                    "staged_output_id": staged["staged_output_id"],
                    "artifact_type": "analysis_note",
                    "title": "Promoted assistant note",
                },
                "before_preview": "",
                "after_preview": "verified",
                "summary": "Promote staged note",
            },
            _update_operation(read_only, {"rows": [{"count": 4}]}, summary="Mutate read-only generated evidence"),
        ],
    )

    with pytest.raises(CandidateWorkspaceToolInvocationError, match="artifact_read_only"):
        complete_workspace_changeset(**changeset)

    artifacts = workspace_service.list_artifacts(session_id)
    assert [artifact["title"] for artifact in artifacts] == ["Read-only SQL result"]
    assert workspace_service.get_artifact(read_only["artifact_id"])["latest_revision"]["content"] == {
        "rows": [{"count": 3}]
    }
    assert workspace_service.get_staged_output(staged["staged_output_id"])["status"] == "staged"


def test_changeset_cannot_promote_staged_output_from_another_session(client):
    session_id = _session()
    other_session_id = _session()
    staged = workspace_service.create_staged_output(
        session_id=other_session_id,
        output_type="analysis_note",
        content="other session note",
        created_by_actor="ai_assistant",
    )

    changeset = dict(
        session_id=session_id,
        summary="Cross-session staged promotion",
        rationale="Must not leak assistant output across sessions.",
        operations=[
            {
                "operation_type": "promote_staged_output",
                "target_artifact_id": None,
                "target_artifact_type": "analysis_note",
                "base_revision_id": None,
                "operation_payload": {
                    "staged_output_id": staged["staged_output_id"],
                    "artifact_type": "analysis_note",
                    "title": "Leaked note",
                },
                "before_preview": "",
                "after_preview": "other session note",
                "summary": "Promote other session staged output",
            }
        ],
    )

    with pytest.raises(CandidateWorkspaceToolInvocationError, match="staged_output_not_visible"):
        complete_workspace_changeset(**changeset)

    assert workspace_service.list_artifacts(session_id) == []
    assert workspace_service.get_staged_output(staged["staged_output_id"])["status"] == "staged"


def test_conversation_poll_during_message_event_write_is_consistent(client, candidate_headers):
    session_id = _session()
    polls = []

    def poll_before_event_write(_connection, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().startswith("INSERT INTO event_logs"):
            response = client.get(
                f"/v1/sessions/{session_id}/workspace/conversation",
                headers=candidate_headers,
            )
            assert response.status_code == 200, response.text
            polls.append(response.json()["items"])

    event.listen(engine, "before_cursor_execute", poll_before_event_write)
    try:
        message = workspace_service.append_message(
            session_id=session_id, role="candidate", body="é" * 4500, created_by_actor="candidate",
            metadata={"interaction_type": "ask"},
        )
    finally:
        event.remove(engine, "before_cursor_execute", poll_before_event_write)

    assert polls == [[]]
    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers,
    )
    assert response.status_code == 200, response.text
    assert [item["message"]["message_id"] for item in response.json()["items"]] == [message["message_id"]]
    stored_event = session_repository.list_events(session_id)[0]
    assert list(stored_event["payload"]) == [
        "message_id", "role", "seq", "interaction_type", "body", "body_truncated",
    ]


def test_message_event_write_failure_rolls_back_message(client):
    session_id = _session()

    def fail_event_write(_connection, _cursor, statement, parameters, _context, _executemany):
        if statement.lstrip().startswith("INSERT INTO event_logs"):
            raise OperationalError(statement, parameters, RuntimeError("injected_event_write_failure"))

    event.listen(engine, "before_cursor_execute", fail_event_write)
    try:
        with pytest.raises(OperationalError, match="injected_event_write_failure"):
            workspace_service.append_message(
                session_id=session_id, role="candidate", body="One", created_by_actor="candidate",
            )
    finally:
        event.remove(engine, "before_cursor_execute", fail_event_write)

    assert workspace_service.list_messages(session_id) == []
    assert session_repository.list_events(session_id) == []


def test_message_id_replay_returns_stored_message_without_another_event(client):
    from datetime import datetime, timezone

    session_id = _session()
    request = dict(
        session_id=session_id, message_id=str(uuid4()), role="candidate", body="One",
        metadata={}, created_by_actor="candidate", created_at=datetime.now(timezone.utc),
    )
    message = store.append_candidate_workspace_message(**request)
    events = session_repository.list_events(session_id)

    assert store.append_candidate_workspace_message(**request) == message
    assert len(events) == 1
    assert session_repository.list_events(session_id) == events
    assert workspace_service.list_messages(session_id) == [message]


def test_append_message_orders_thread_and_validates_input(client):
    session_id = _session()

    first = workspace_service.append_message(
        session_id=session_id,
        role="candidate",
        body="Where should I start?",
        created_by_actor="candidate",
    )
    second = workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="Open the brief, then review the source pack.",
        created_by_actor="ai_assistant",
    )

    assert first["seq"] == 1
    assert second["seq"] == 2
    thread = workspace_service.list_messages(session_id)
    assert [item["seq"] for item in thread] == [1, 2]
    assert [item["role"] for item in thread] == ["candidate", "assistant"]
    assert thread[0]["body"] == "Where should I start?"

    with pytest.raises(WorkspaceError, match="invalid_message_role"):
        workspace_service.append_message(
            session_id=session_id,
            role="reviewer",
            body="not allowed",
            created_by_actor="reviewer",
        )
    with pytest.raises(WorkspaceError, match="message_body_required"):
        workspace_service.append_message(
            session_id=session_id,
            role="candidate",
            body="   ",
            created_by_actor="candidate",
        )


@pytest.mark.parametrize("policy,role,body", [
    ({"raw_content_opt_in": True}, "candidate", "Where should I start?"),
    ({"raw_content_opt_in": True}, "candidate", "é" * 3500),
    ({"raw_content_opt_in": True}, "candidate", "é" * 4000),
    ({"raw_content_opt_in": True}, "candidate", "é" * 4500),
    ({"raw_content_opt_in": False}, "candidate", "Where should I start?"),
    ({"raw_content_opt_in": False}, "candidate", "é" * 4500),
    ({}, "candidate", "é" * 4500),
    ({"raw_content_opt_in": True}, "assistant", "é" * 4500),
    ({"raw_content_opt_in": False}, "assistant", "Where should I start?"),
    ({}, "assistant", "é" * 4000),
], ids=["candidate-short", "candidate-below-limit", "candidate-at-limit", "candidate-truncated",
        "opt-out-short", "opt-out-long", "missing-consent", "assistant-opt-in", "assistant-opt-out", "assistant-default"])
def test_append_message_event_captures_bounded_candidate_body_only_with_opt_in(
    client, policy, role, body,
):
    session_id = str(create_frozen_session(policy=policy, status="active").id)

    message = workspace_service.append_message(
        session_id=session_id,
        role=role,
        body=body,
        created_by_actor=role,
    )

    events = [
        event
        for event in session_repository.list_events(session_id)
        if event.get("event_type") == "workspace_message_appended"
    ]
    assert events
    payload = events[-1]["payload"]
    assert payload["message_id"] == message["message_id"]
    assert payload["role"] == role
    assert payload["seq"] == 1
    assert events[-1]["producer"] == ("candidate_workspace" if role == "candidate" else "assistant")
    assert events[-1]["actor"] == role
    assert events[-1]["trust_class"] == "server_authoritative"
    if role == "candidate" and policy.get("raw_content_opt_in"):
        assert payload["body"] == body[:4000]
        assert payload.get("body_truncated") is (True if len(body) > 4000 else None)
        from app.services.scoring import _event_trace_for_prompt
        assert _event_trace_for_prompt(events)[0]["payload"]["body"] == body[:4000]
    else:
        assert "body" not in payload
        assert "body_truncated" not in payload


def test_session_progress_derives_states_from_backend_state(client):
    session_id = _session()

    assert workspace_service.session_progress(session_id) == []

    workspace_service.append_message(
        session_id=session_id,
        role="candidate",
        body="Starting now.",
        created_by_actor="candidate",
    )
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Progress memo",
        content="Before",
        created_by_actor="candidate",
    )
    changeset = seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="Revise memo",
        rationale="Tighten the recommendation.",
        operations=[_update_operation(artifact, "After")],
    )

    assert workspace_service.session_progress(session_id) == []

    set_legacy_changeset_status(changeset["changeset_id"], "denied")
    assert workspace_service.session_progress(session_id) == []

    stale_artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Stale memo",
        content="Initial",
        created_by_actor="candidate",
    )
    failed = seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="This proposal will fail",
        rationale="Exercise stale revision handling.",
        operations=[_update_operation(stale_artifact, "Proposed")],
    )
    workspace_service.append_revision(
        artifact_id=stale_artifact["artifact_id"],
        base_revision_id=stale_artifact["latest_revision_id"],
        content="Candidate update",
        created_by_actor="candidate",
    )
    assert set_legacy_changeset_status(failed["changeset_id"], "apply_failed", error_code="stale_base_revision")["status"] == "apply_failed"
    assert workspace_service.session_progress(session_id) == []

    applied = seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="Add evidence caveat",
        rationale="Make the limitation visible.",
        operations=[_update_operation(artifact, "After")],
    )
    set_legacy_changeset_status(applied["changeset_id"], "applied")

    second_artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Stakeholder note",
        content="Draft",
        created_by_actor="candidate",
    )
    second = seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="Clarify stakeholder note",
        rationale="Make the owner explicit.",
        operations=[_update_operation(second_artifact, "Owner: Ops")],
    )
    set_legacy_changeset_status(second["changeset_id"], "applied")

    expected = [
        {
            "key": applied["changeset_id"],
            "label": "Add evidence caveat",
            "state": "done",
        },
        {
            "key": second["changeset_id"],
            "label": "Clarify stakeholder note",
            "state": "done",
        },
    ]
    assert workspace_service.session_progress(session_id) == expected
    assert workspace_service.session_progress(session_id) == expected


def test_session_progress_fails_closed_on_applied_row_without_applied_event(client):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Memo",
        content="Before",
        created_by_actor="candidate",
    )
    changeset = seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="Revise memo",
        rationale="Candidate approved the revision.",
        operations=[_update_operation(artifact, "After")],
    )
    store.candidate_workspace_change_sets[changeset["changeset_id"]] = {
        **changeset,
        "status": "applied",
        "applied_at": changeset["created_at"],
    }

    with pytest.raises(
        StreamSliceError,
        match="malformed_applied_changeset_progress",
    ):
        workspace_service.session_progress(session_id)


def test_session_progress_fails_closed_when_applied_timestamp_is_missing(client):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Memo",
        content="Before",
        created_by_actor="candidate",
    )
    changeset = seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="Revise memo",
        rationale="Candidate approved the revision.",
        operations=[_update_operation(artifact, "After")],
    )
    applied = set_legacy_changeset_status(changeset["changeset_id"], "applied")
    store.candidate_workspace_change_sets[applied["changeset_id"]] = {
        **applied,
        "applied_at": None,
    }

    with pytest.raises(
        StreamSliceError,
        match="malformed_applied_changeset_progress",
    ):
        workspace_service.session_progress(session_id)


def test_session_progress_fails_closed_on_duplicate_applied_event(client):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Memo",
        content="Before",
        created_by_actor="candidate",
    )
    changeset = seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="Revise memo",
        rationale="Candidate approved the revision.",
        operations=[_update_operation(artifact, "After")],
    )
    applied = set_legacy_changeset_status(changeset["changeset_id"], "applied")
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "changeset_applied",
                "payload": {
                    "changeset_id": applied["changeset_id"],
                    "summary": applied["summary"],
                    "status": "applied",
                    "operation_count": len(applied["operations"]),
                    "supersedes_changeset_id": applied[
                        "supersedes_changeset_id"
                    ],
                },
            }
        ],
        producer="candidate_workspace_system",
    )

    with pytest.raises(
        StreamSliceError,
        match="malformed_applied_changeset_progress",
    ):
        workspace_service.session_progress(session_id)


def test_session_progress_fails_closed_on_applied_event_for_denied_changeset(client):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Memo",
        content="Before",
        created_by_actor="candidate",
    )
    changeset = seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="Revise memo",
        rationale="Candidate reviews the revision.",
        operations=[_update_operation(artifact, "After")],
    )
    denied = set_legacy_changeset_status(changeset["changeset_id"], "denied")
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "changeset_applied",
                "payload": {
                    "changeset_id": denied["changeset_id"],
                    "summary": denied["summary"],
                    "status": "applied",
                    "operation_count": len(denied["operations"]),
                    "supersedes_changeset_id": denied[
                        "supersedes_changeset_id"
                    ],
                },
            }
        ],
        producer="candidate_workspace_system",
    )

    with pytest.raises(
        StreamSliceError,
        match="malformed_applied_changeset_progress",
    ):
        workspace_service.session_progress(session_id)


# --- Cowork brief snapshot (WS10 B1; D26 / D14.1) ---------------------------------


def test_compute_cowork_brief_excludes_reviewer_only_material(client):
    family = create_candidate_workspace_family()

    brief = compute_cowork_brief(family, tenant_id="tenant_a")

    serialized = json.dumps(brief)
    assert "reviewer/key.json" not in serialized
    for marker in (
        "known_traps",
        "instructor_key",
        "proposal_summary_key",
        "hidden_ground_truth",
        "known_failure_cases",
        "gold_resolution",
    ):
        assert marker not in serialized
    labels = {deliverable["label"] for deliverable in brief["deliverables"]}
    assert labels == {
        "Action plan",
        "Stakeholder note",
    }


def test_compute_cowork_brief_rejects_multiple_primary_sources(client):
    family = create_candidate_workspace_family()
    case = case_repository.get_case(family.case_id)
    pack = source_pack_repository.get_pack(case.source_pack_id)
    sources = [
        item for item in pack.materials if item.metadata.get("candidate_visible") is True
    ][:2]
    for source in sources:
        source.metadata["primary_source"] = True
        source.metadata["primary_source_label"] = "Open source"
    source_pack_repository.save_pack(pack)

    with pytest.raises(CoworkBriefError, match="cowork_brief_primary_source_multiple"):
        compute_cowork_brief(family, tenant_id="tenant_a")


def test_compute_cowork_brief_requires_deliverable_label(client):
    family = create_candidate_workspace_family()
    case = case_repository.get_case(family.case_id)
    pack = source_pack_repository.get_pack(case.source_pack_id)
    material = next(
        item
        for item in pack.materials
        if item.metadata.get("deliverable") == "action_plan"
    )
    material.metadata.pop("deliverable_label")
    source_pack_repository.save_pack(pack)

    with pytest.raises(
        CoworkBriefError,
        match="cowork_brief_deliverable_label_required:action_plan",
    ):
        compute_cowork_brief(family, tenant_id="tenant_a")


def test_compute_cowork_brief_from_snapshot_requires_deliverable_label(client):
    family = create_candidate_workspace_family()
    snapshot = build_instrument_snapshot(family, tenant_id="tenant_a")
    material = next(
        item
        for item in snapshot["pack"]["materials"]
        if item["metadata"].get("deliverable") == "action_plan"
    )
    material["metadata"]["deliverable_label"] = " "

    with pytest.raises(
        CoworkBriefError,
        match="cowork_brief_deliverable_label_required:action_plan",
    ):
        compute_cowork_brief_from_snapshot(snapshot)


def test_compute_cowork_brief_requires_a_resolvable_source_pack(client):
    family = create_candidate_workspace_family()

    with pytest.raises(CoworkBriefError):
        compute_cowork_brief(family, tenant_id="tenant_other")


# Workspace progress and redacted reviewer-thread projections.


def _stream_all_done_session() -> str:
    """A workspace session whose stream implies collaborate/review/submit done."""
    session_id = _session()
    workspace_service.append_message(
        session_id=session_id, role="candidate", body="Starting now.", created_by_actor="candidate"
    )
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type="report", title="Memo", content="Before", created_by_actor="candidate"
    )
    changeset = seed_legacy_workspace_changeset(
        session_id=session_id, summary="Revise", rationale="Tighten.", operations=[_update_operation(artifact, "After")]
    )
    set_legacy_changeset_status(changeset["changeset_id"], "denied")
    session = session_repository.get_session(session_id)
    session.status = "submitted"
    session_repository.save_session(session)
    return session_id


def test_session_progress_projection_is_pure_and_omits_attempt_rows(client):
    """B6: ``session_progress`` is a pure function of (stream + inputs) whose
    candidate-visible output omits inert per-attempt stages even when the C4
    ``flow_config`` declares a two-attempt mode."""
    session_id = _stream_all_done_session()

    from app.projections import load_stream_slice, session_progress

    stream = load_stream_slice(session_id, tenant_id="tenant_a")
    session_obj = session_repository.get_session(session_id)

    flow_config = {
        "attempt_mode": "two_attempt",
        "attempts": [{"key": "attempt_1"}, {"key": "attempt_2"}],
    }
    first = session_progress(stream, session=session_obj, flow_config=flow_config)
    second = session_progress(stream, session=session_obj, flow_config=flow_config)

    # Pure: identical (stream + inputs) -> identical output.
    assert first == second

    keys = [step["key"] for step in first]
    assert keys == []

    # Single-attempt shape has the same candidate-visible progress rows.
    single = session_progress(stream, session=session_obj, flow_config=None)
    single_keys = [step["key"] for step in single]
    assert single_keys == keys


def test_reviewer_thread_projection_is_seq_ordered_and_d14_redacted(client, reviewer_headers):
    """B6: the reviewer thread is an audience-redacted projection of the
    seq-ordered messages — candidate-visible only; no traps / rubric keys /
    hidden ground truth / reviewer-only grounding leak through (D14)."""
    session_id = _session()
    workspace_service.append_message(
        session_id=session_id, role="candidate", body="Where should I start?", created_by_actor="candidate"
    )
    # An assistant message whose metadata stashes reviewer-only grounding.
    workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="Open the brief, then review the source pack.",
        created_by_actor="ai_assistant",
        metadata={
            "hidden_ground_truth": "the seeded trap is on row 7",
            "known_traps": ["duplicate_rows"],
            "rubric_dimension_key": "data_hygiene",
            "instructor_key": "answer-key",
        },
    )

    from app.projections import load_stream_slice, reviewer_thread

    stream = load_stream_slice(session_id, tenant_id="tenant_a")
    thread = reviewer_thread(stream)

    # Seq-ordered candidate/assistant messages.
    assert [message["seq"] for message in thread] == [1, 2]
    assert [message["role"] for message in thread] == ["candidate", "assistant"]
    assert thread[0]["body"] == "Where should I start?"

    # D14: the projection whitelists candidate-visible fields and drops metadata.
    assert all(set(message.keys()) == {"seq", "role", "body", "created_at"} for message in thread)
    serialized = json.dumps(thread)
    for marker in (
        "hidden_ground_truth",
        "known_traps",
        "rubric_dimension_key",
        "instructor_key",
        "metadata",
    ):
        assert marker not in serialized

    # The reviewer-evidence endpoint returns the same redacted projection.
    response = client.get(f"/v1/sessions/{session_id}/workspace/thread-history", headers=reviewer_headers)
    assert response.status_code == 200
    payload = response.json()
    assert [message["seq"] for message in payload["messages"]] == [1, 2]
    endpoint_serialized = json.dumps(payload)
    for marker in ("hidden_ground_truth", "known_traps", "instructor_key"):
        assert marker not in endpoint_serialized


def test_message_seq_is_db_unique_under_the_locked_allocator(client):
    """The allocator assigns consecutive message numbers. The unique index on
    (tenant_id, session_id, seq) rejects duplicate numbers within a session."""
    from datetime import datetime, timezone

    from sqlalchemy.exc import IntegrityError

    from app.db.session import SessionLocal
    from app.models.workspace import CandidateWorkspaceMessageModel

    session_id = _session()
    first = workspace_service.append_message(
        session_id=session_id, role="candidate", body="One", created_by_actor="candidate"
    )
    second = workspace_service.append_message(
        session_id=session_id, role="assistant", body="Two", created_by_actor="ai_assistant"
    )
    assert [first["seq"], second["seq"]] == [1, 2]  # contiguous + unique

    with pytest.raises(IntegrityError):
        with SessionLocal() as db:
            db.add(
                CandidateWorkspaceMessageModel(
                    message_id=str(uuid4()),
                    tenant_id="tenant_a",
                    session_id=session_id,
                    role="candidate",
                    body="duplicate-seq",
                    metadata_json={},
                    seq=first["seq"],  # duplicate (tenant_id, session_id, seq)
                    created_by_actor="candidate",
                    created_at=datetime.now(timezone.utc),
                )
            )
            db.commit()
