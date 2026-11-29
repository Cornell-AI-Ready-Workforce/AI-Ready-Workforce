from __future__ import annotations

import base64
import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from helpers import create_frozen_session
from workspace_helpers import seed_requested_tool_invocation
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_change_compilers import (
    CompiledCandidateWorkspaceChangeSet,
)
from app.content.candidate_workspace_identity import canonical_tool_result
from app.services.candidate_workspace_tool_invocations import (
    CandidateWorkspaceToolInvocationError,
    complete_changeset_tool_invocation,
    complete_shell_tool_invocation,
    fail_changeset_tool_invocation,
)
from app.repositories.runtime import session_repository
from app.repositories.store import store


def _session() -> str:
    return str(
        create_frozen_session(
            tenant_id="tenant_a",
            candidate_id="candidate_1",
            policy={"assistant_mode": "assessment_ai_assisted"},
            status="active",
        ).id
    )


def _requested_invocation(
    session_id: str,
    *,
    tool_name: str = "shell",
    step_index: int = 0,
    assistant_turn_id: str | None = None,
    request_message_id: str | None = None,
) -> dict:
    invocation_id = str(uuid4())
    return seed_requested_tool_invocation(
        invocation_id=invocation_id,
        tenant_id="tenant_a",
        session_id=session_id,
        assistant_turn_id=assistant_turn_id or str(uuid4()),
        request_message_id=request_message_id or str(uuid4()),
        step_index=step_index,
        provider_tool_call_id=f"call-{invocation_id}",
        tool_name=tool_name,
        arguments=(
            {"command": "printf report"}
            if tool_name == "shell"
            else {"summary": "Draft report"}
        ),
    )


def _generated_file(path: str, content: bytes) -> dict:
    return {
        "path": path,
        "content_base64": base64.b64encode(content).decode("ascii"),
        "size_bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
    }


def test_shell_completion_atomically_stages_outputs_and_exact_retry_is_noop(
    client,
) -> None:
    session_id = _session()
    invocation = _requested_invocation(session_id)
    raw_result = {
        "ok": True,
        "exit_code": 0,
        "stdout": "created two reports",
        "stderr": "",
        "stdout_truncated": False,
        "stderr_truncated": False,
        "error": None,
        "runtime_ms": 17,
        "runtime_backend": "docker",
        "generated_files": [
            _generated_file("reports/b.txt", b"second"),
            _generated_file("reports/a.txt", b"first"),
        ],
    }

    completed = complete_shell_tool_invocation(invocation, raw_result)

    assert completed["status"] == "completed"
    assert completed["result"]["generated_file_count"] == 2
    assert "generated_files" not in completed["result"]
    assert "content_base64" not in canonical_tool_result(completed["result"])
    assert "raw_result_sha256" not in completed["result"]
    assert len(canonical_tool_result(completed["result"]).encode("utf-8")) < 32_000
    expected_ids = [
        str(
            uuid5(
                NAMESPACE_URL,
                f"aiw:candidate-workspace-shell-output:{invocation['invocation_id']}:{path}",
            )
        )
        for path in ("reports/a.txt", "reports/b.txt")
    ]
    assert [
        item["staged_output_id"] for item in completed["result"]["staged_outputs"]
    ] == expected_ids
    assert [item["path"] for item in completed["result"]["staged_outputs"]] == [
        "reports/a.txt",
        "reports/b.txt",
    ]
    persisted = [
        store.candidate_workspace_staged_outputs[item_id] for item_id in expected_ids
    ]
    assert [row["content"]["data"] for row in persisted] == [
        base64.b64encode(b"first").decode("ascii"),
        base64.b64encode(b"second").decode("ascii"),
    ]
    events = session_repository.list_events(session_id)
    assert [event["event_type"] for event in events] == [
        "assistant_output_staged",
        "assistant_output_staged",
        "assistant_workspace_tool_completed",
    ]

    counts_before = (
        len(store.candidate_workspace_staged_outputs.values()),
        len(events),
        completed["completed_at"],
    )
    promoted = store.candidate_workspace_staged_outputs[expected_ids[0]]
    promoted["status"] = "promoted"
    store.candidate_workspace_staged_outputs[expected_ids[0]] = promoted
    retried = complete_shell_tool_invocation(invocation, raw_result)

    assert retried == completed
    assert (
        len(store.candidate_workspace_staged_outputs.values()),
        len(session_repository.list_events(session_id)),
        retried["completed_at"],
    ) == counts_before


def test_shell_completion_isolated_by_turn_when_request_message_is_retried(
    client,
) -> None:
    session_id = _session()
    request_message_id = str(uuid4())
    first_turn_id = str(uuid4())
    second_turn_id = str(uuid4())
    first = _requested_invocation(
        session_id,
        assistant_turn_id=first_turn_id,
        request_message_id=request_message_id,
    )
    second = _requested_invocation(
        session_id,
        assistant_turn_id=second_turn_id,
        request_message_id=request_message_id,
    )
    raw_result = {
        "ok": True,
        "exit_code": 0,
        "stdout": "created report",
        "stderr": "",
        "generated_files": [_generated_file("report.txt", b"report")],
    }

    first_completed = complete_shell_tool_invocation(first, raw_result)
    second_completed = complete_shell_tool_invocation(second, raw_result)

    assert first_completed["status"] == "completed"
    assert second_completed["status"] == "completed"
    assert first_completed["invocation_id"] != second_completed["invocation_id"]
    events = session_repository.list_events(session_id)
    assert [event["event_type"] for event in events] == [
        "assistant_output_staged",
        "assistant_workspace_tool_completed",
        "assistant_output_staged",
        "assistant_workspace_tool_completed",
    ]
    assert len({event["producer_event_id"] for event in events}) == 4
    assert {
        event["payload"]["assistant_turn_id"]
        for event in events
        if event["event_type"] == "assistant_workspace_tool_completed"
    } == {first_turn_id, second_turn_id}


def test_shell_completion_rolls_back_every_effect_on_event_conflict(client) -> None:
    session_id = _session()
    invocation = _requested_invocation(session_id)
    raw_result = {
        "ok": True,
        "exit_code": 0,
        "stdout": "done",
        "stderr": "",
        "generated_files": [_generated_file("report.txt", b"report")],
    }
    conflict_id = f"assistant-turn-tool-completed:{invocation['assistant_turn_id']}:{invocation['step_index']}"
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_workspace_tool_completed",
                "payload": {"different": True},
                "producer_event_id": conflict_id,
            }
        ],
        producer="assistant",
    )

    with pytest.raises(
        CandidateWorkspaceToolInvocationError,
        match="assistant_turn_state_malformed",
    ):
        complete_shell_tool_invocation(invocation, raw_result)

    assert (
        store.candidate_workspace_tool_invocations[invocation["invocation_id"]][
            "status"
        ]
        == "requested"
    )
    assert store.candidate_workspace_staged_outputs.values() == []
    assert len(session_repository.list_events(session_id)) == 1


def test_shell_completion_rejects_mismatched_retry_and_cross_session_receipt(
    client,
) -> None:
    session_id = _session()
    other_session_id = _session()
    invocation = _requested_invocation(session_id)
    raw_result = {
        "ok": True,
        "exit_code": 0,
        "stdout": "done",
        "stderr": "",
        "generated_files": [_generated_file("report.txt", b"report")],
    }
    complete_shell_tool_invocation(invocation, raw_result)

    with pytest.raises(
        CandidateWorkspaceToolInvocationError,
        match="assistant_turn_state_malformed",
    ):
        complete_shell_tool_invocation(
            invocation,
            {**raw_result, "stdout": "different"},
        )
    with pytest.raises(
        CandidateWorkspaceToolInvocationError,
        match="assistant_turn_state_malformed",
    ):
        complete_shell_tool_invocation(
            {**invocation, "session_id": other_session_id},
            raw_result,
        )


def _compiled_changeset(
    *,
    supersede_pending: bool = True,
    content: str = "After",
) -> CompiledCandidateWorkspaceChangeSet:
    return CompiledCandidateWorkspaceChangeSet(
        summary="Revise candidate memo",
        rationale="Apply the requested revision.",
        operations=(
            {
                "operation_type": "update_artifact",
                "target_artifact_id": str(uuid4()),
                "target_artifact_type": "report",
                "base_revision_id": str(uuid4()),
                "operation_payload": {
                    "content": content,
                    "metadata": {"path": "memo.md"},
                },
                "before_preview": "Before",
                "after_preview": content,
                "summary": "Revise memo",
            },
        ),
        supersede_pending=supersede_pending,
    )


def _real_compiled_changeset(session_id: str, *, count: int = 1):
    artifacts = [
        workspace_service.create_artifact(
            session_id=session_id,
            artifact_type="report",
            title=f"Memo {index}",
            content="Before",
            created_by_actor="candidate",
            metadata={"path": f"memo-{index}.md"},
        )
        for index in range(count)
    ]
    operations = tuple(
        {
            **_compiled_changeset().operations[0],
            "target_artifact_id": artifact["artifact_id"],
            "base_revision_id": artifact["latest_revision_id"],
            "operation_payload": {
                "content": "After",
                "metadata": artifact["latest_revision"]["metadata"],
            },
        }
        for artifact in artifacts
    )
    return artifacts, CompiledCandidateWorkspaceChangeSet(
        summary="Revise memos",
        rationale="Requested revision.",
        operations=operations,
        supersede_pending=True,
    )


@pytest.mark.parametrize("constraint_name", [None, "ck_candidate_workspace_revision_attribution"])
def test_changeset_persistence_failure_logs_safe_diagnostics(client, monkeypatch, caplog, constraint_name):
    session_id = _session()
    invocation = _requested_invocation(session_id, tool_name="write")
    _, compiled = _real_compiled_changeset(session_id)
    sensitive_text = "candidate-private-content-must-not-be-logged"
    if constraint_name is None:
        failure = SQLAlchemyError(sensitive_text)
    else:
        original = Exception(sensitive_text)
        original.diag = SimpleNamespace(constraint_name=constraint_name)
        failure = IntegrityError("INSERT revision", {"content": sensitive_text}, original)

    def fail_persistence(**kwargs):
        raise failure

    monkeypatch.setattr(store, "complete_candidate_workspace_changeset_tool_invocation", fail_persistence)
    with pytest.raises(CandidateWorkspaceToolInvocationError, match="changeset_persistence_failed"):
        complete_changeset_tool_invocation(invocation, compiled, 12)
    records = [record for record in caplog.records
               if record.name == "app.services.candidate_workspace_tool_invocations"]
    assert len(records) == 1
    assert f"exception_class={type(failure).__name__}" in records[0].getMessage()
    assert f"constraint_name={constraint_name}" in records[0].getMessage()
    assert records[0].exc_info is None
    assert sensitive_text not in caplog.text


def test_changeset_completion_applies_and_replays_without_second_revision(client):
    session_id = _session()
    invocation = _requested_invocation(session_id, tool_name="write")
    artifacts, compiled = _real_compiled_changeset(session_id)
    terminal = {
        "event_type": "assistant_turn_completed",
        "payload": {
            "assistant_turn_id": invocation["assistant_turn_id"],
            "request_message_id": invocation["request_message_id"],
        },
        "producer_event_id": f"assistant-turn-terminal:{invocation['assistant_turn_id']}",
    }
    completed = complete_changeset_tool_invocation(
        invocation, compiled, 12, turn_completed_event=terminal
    )
    changeset = store.candidate_workspace_change_sets[completed["result"]["changeset_id"]]
    assert completed["result"]["status"] == changeset["status"] == "applied"
    assert changeset["applied_at"] is not None
    assert changeset["decided_at"] is None
    artifact = workspace_service.get_artifact(artifacts[0]["artifact_id"])
    revision = artifact["latest_revision"]
    assert revision["content"] == "After"
    assert revision["created_by_actor"] == "assistant"
    assert revision["creation_reason"] == "changeset_apply"
    assert revision["created_from_changeset_id"] == changeset["changeset_id"]
    events = session_repository.list_events(session_id)
    kinds = [event["event_type"] for event in events]
    assert kinds.count("changeset_applied") == 1
    applied = next(event for event in events if event['event_type'] == 'changeset_applied')
    assert applied['payload']['revisions'] == [dict(artifact_id=artifact['artifact_id'], revision_id=revision['revision_id'])]
    assert "changeset_allowed" not in kinds
    assert "changeset_denied" not in kinds
    assert kinds[-1] == "assistant_turn_completed"
    assert complete_changeset_tool_invocation(
        invocation, compiled, 12, turn_completed_event=terminal
    ) == completed
    assert session_repository.list_events(session_id) == events
    assert len(workspace_service.list_revisions(artifact["artifact_id"])) == 2


@pytest.mark.parametrize("closed", ["submitted", "expired"])
def test_changeset_completion_refuses_terminal_session_without_writes(client, closed):
    session_id = _session()
    invocation = _requested_invocation(session_id, tool_name="write")
    artifacts, compiled = _real_compiled_changeset(session_id)
    session = store.sessions[session_id]
    if closed == "submitted":
        session["status"] = "submitted"
        error = "candidate_workspace_mutation_closed"
    else:
        session["policy"] = {**session["policy"], "time_limit_minutes": 1}
        session_repository.append_events(
            session_id,
            [{"event_type": "session_started", "payload": {"source": "preflight_accepted"},
              "occurred_at": datetime.now(timezone.utc) - timedelta(minutes=2)}],
            producer="session_lifecycle",
        )
        error = "candidate_session_time_expired"
    store.sessions[session_id] = session
    events = session_repository.list_events(session_id)
    with pytest.raises(CandidateWorkspaceToolInvocationError, match=error):
        complete_changeset_tool_invocation(invocation, compiled, 12)
    assert not store.candidate_workspace_change_sets.values()
    assert len(workspace_service.list_revisions(artifacts[0]["artifact_id"])) == 1
    assert session_repository.list_events(session_id) == events


def test_changeset_completion_stale_second_file_rolls_back_all_files(client):
    session_id = _session()
    invocation = _requested_invocation(session_id, tool_name="write")
    artifacts, compiled = _real_compiled_changeset(session_id, count=2)
    compiled.operations[1]["base_revision_id"] = str(uuid4())
    with pytest.raises(CandidateWorkspaceToolInvocationError, match="stale_base_revision"):
        complete_changeset_tool_invocation(invocation, compiled, 12)
    assert not store.candidate_workspace_change_sets.values()
    assert session_repository.list_events(session_id) == []
    for artifact in artifacts:
        assert workspace_service.get_artifact(artifact["artifact_id"])["latest_revision_id"] == artifact["latest_revision_id"]
        assert len(workspace_service.list_revisions(artifact["artifact_id"])) == 1
    assert store.candidate_workspace_tool_invocations[invocation["invocation_id"]]["status"] == "requested"


def test_changeset_completion_rejects_mismatch_and_cross_tenant_receipt(
    client,
) -> None:
    session_id = _session()
    invocation = _requested_invocation(session_id, tool_name="patch")
    _, compiled = _real_compiled_changeset(session_id)
    complete_changeset_tool_invocation(invocation, compiled, 12)

    with pytest.raises(
        CandidateWorkspaceToolInvocationError,
        match="assistant_turn_state_malformed",
    ):
        complete_changeset_tool_invocation(
            invocation,
            _compiled_changeset(supersede_pending=False, content="Different"),
            12,
        )
    with pytest.raises(
        CandidateWorkspaceToolInvocationError,
        match="assistant_turn_state_malformed",
    ):
        complete_changeset_tool_invocation(
            {**invocation, "tenant_id": "tenant_b"},
            compiled,
            12,
        )


def test_changeset_failure_atomically_persists_receipt_and_terminal_evidence(
    client,
) -> None:
    session_id = _session()
    invocation = _requested_invocation(session_id, tool_name="patch")

    failed = fail_changeset_tool_invocation(
        invocation,
        error_code="patch_hunk_not_found",
        instruction_length=27,
        turn_persona_payload={"assistant_persona": "legacy"},
    )

    assert failed["status"] == "failed"
    assert failed["error_code"] == "patch_hunk_not_found"
    events = session_repository.list_events(session_id)
    assert events[-1]["payload"]["assistant_persona"] == "legacy"
    assert [event["event_type"] for event in events] == [
        "assistant_changeset_prepare_requested",
        "assistant_changeset_prepare_failed",
        "assistant_workspace_tool_failed",
        "assistant_turn_failed",
    ]
    assert all(
        event["payload"].get("assistant_tool_invocation_id")
        == invocation["invocation_id"]
        for event in events[:-1]
    )

    retried = fail_changeset_tool_invocation(
        invocation,
        error_code="patch_hunk_not_found",
        instruction_length=27,
        turn_persona_payload={"assistant_persona": "legacy"},
    )
    assert retried == failed
    assert len(session_repository.list_events(session_id)) == 4


def test_changeset_failure_isolated_by_turn_when_request_message_is_retried(
    client,
) -> None:
    session_id = _session()
    request_message_id = str(uuid4())
    first_turn_id = str(uuid4())
    second_turn_id = str(uuid4())
    first = _requested_invocation(
        session_id,
        tool_name="patch",
        assistant_turn_id=first_turn_id,
        request_message_id=request_message_id,
    )
    second = _requested_invocation(
        session_id,
        tool_name="patch",
        assistant_turn_id=second_turn_id,
        request_message_id=request_message_id,
    )

    first_failed = fail_changeset_tool_invocation(
        first,
        error_code="patch_hunk_not_found",
        instruction_length=27,
        turn_persona_payload={"assistant_persona": "legacy"},
    )
    second_failed = fail_changeset_tool_invocation(
        second,
        error_code="patch_hunk_not_found",
        instruction_length=27,
        turn_persona_payload={"assistant_persona": "legacy"},
    )

    assert first_failed["status"] == "failed"
    assert second_failed["status"] == "failed"
    events = session_repository.list_events(session_id)
    assert [event["event_type"] for event in events] == [
        "assistant_changeset_prepare_requested",
        "assistant_changeset_prepare_failed",
        "assistant_workspace_tool_failed",
        "assistant_turn_failed",
        "assistant_changeset_prepare_requested",
        "assistant_changeset_prepare_failed",
        "assistant_workspace_tool_failed",
        "assistant_turn_failed",
    ]
    assert len({event["producer_event_id"] for event in events}) == 8
    assert {
        event["payload"]["assistant_turn_id"]
        for event in events
        if event["event_type"] == "assistant_turn_failed"
    } == {first_turn_id, second_turn_id}


def test_changeset_failure_rolls_back_receipt_on_event_conflict(client) -> None:
    session_id = _session()
    invocation = _requested_invocation(session_id, tool_name="edit")
    conflict_id = f"assistant-turn-prepare-failed:{invocation['assistant_turn_id']}"
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_changeset_prepare_failed",
                "payload": {"different": True},
                "producer_event_id": conflict_id,
            }
        ],
        producer="assistant_changeset",
    )

    with pytest.raises(
        CandidateWorkspaceToolInvocationError,
        match="assistant_turn_state_malformed",
    ):
        fail_changeset_tool_invocation(
            invocation,
            error_code="edit_old_text_not_found",
            instruction_length=19,
            turn_persona_payload={"assistant_persona": "legacy"},
        )

    assert store.candidate_workspace_tool_invocations[
        invocation["invocation_id"]
    ]["status"] == "requested"
    assert len(session_repository.list_events(session_id)) == 1


def _shell_promotion(
    session_id: str,
    *,
    path: str = "reports/result.txt",
) -> tuple[CompiledCandidateWorkspaceChangeSet, str, dict]:
    content = b"verified output"
    metadata = {
        "path": path,
        "sha256": hashlib.sha256(content).hexdigest(),
        "size_bytes": len(content),
        "source_tool": "shell",
    }
    staged_output_id = str(uuid4())
    now = datetime.now(timezone.utc)
    store.candidate_workspace_staged_outputs[staged_output_id] = {
        "staged_output_id": staged_output_id,
        "tenant_id": "tenant_a",
        "session_id": session_id,
        "output_type": "assistant_shell_file",
        "content": {
            "encoding": "base64",
            "data": base64.b64encode(content).decode("ascii"),
        },
        "metadata": metadata,
        "status": "staged",
        "created_by_actor": "ai_assistant",
        "created_at": now,
    }
    compiled = CompiledCandidateWorkspaceChangeSet(
        summary="Promote shell output", rationale="Use the staged bytes.",
        operations=tuple([
            {
                "operation_type": "promote_staged_output",
                "target_artifact_id": None,
                "target_artifact_type": "report",
                "base_revision_id": None,
                "operation_payload": {
                    "staged_output_id": staged_output_id,
                    "artifact_type": "report",
                    "title": "Shell report",
                    "metadata": metadata,
                },
                "before_preview": "",
                "after_preview": "verified output",
                "summary": "Promote verified output",
            }
        ]), supersede_pending=True,
    )
    return compiled, staged_output_id, metadata


@pytest.mark.parametrize(
    "tampered_content,tampered_metadata",
    [
        ({"encoding": "base64", "data": "not-base64"}, None),
        (
            {
                "encoding": "base64",
                "data": base64.b64encode(b"different bytes").decode("ascii"),
            },
            None,
        ),
        (None, {"source_tool": "other"}),
    ],
)
def test_apply_revalidates_shell_staged_output_integrity_inside_transaction(
    client,
    tampered_content: dict | None,
    tampered_metadata: dict | None,
) -> None:
    session_id = _session()
    compiled, staged_output_id, _ = _shell_promotion(session_id)
    staged = store.candidate_workspace_staged_outputs[staged_output_id]
    if tampered_content is not None:
        staged["content"] = tampered_content
    if tampered_metadata is not None:
        staged["metadata"] = {**staged["metadata"], **tampered_metadata}
    store.candidate_workspace_staged_outputs[staged_output_id] = staged

    with pytest.raises(
        CandidateWorkspaceToolInvocationError,
        match="staged_output_integrity_changed",
    ):
        complete_changeset_tool_invocation(
            _requested_invocation(session_id, tool_name="write"), compiled, 12
        )

    assert (
        store.candidate_workspace_staged_outputs[staged_output_id]["status"] == "staged"
    )
    assert not store.candidate_workspace_change_sets.values()
    assert workspace_service.list_artifacts(session_id) == []


def test_apply_rejects_shell_promotion_path_collision_inside_transaction(
    client,
) -> None:
    session_id = _session()
    path = "reports/result.txt"
    existing = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Existing report",
        content="existing",
        created_by_actor="candidate",
        metadata={"path": path},
    )
    compiled, staged_output_id, _ = _shell_promotion(
        session_id,
        path=path,
    )

    with pytest.raises(CandidateWorkspaceToolInvocationError, match="artifact_path_exists"):
        complete_changeset_tool_invocation(
            _requested_invocation(session_id, tool_name="write"), compiled, 12
        )

    assert (
        store.candidate_workspace_staged_outputs[staged_output_id]["status"] == "staged"
    )
    assert not store.candidate_workspace_change_sets.values()
    assert [
        artifact["artifact_id"]
        for artifact in workspace_service.list_artifacts(session_id)
    ] == [existing["artifact_id"]]
