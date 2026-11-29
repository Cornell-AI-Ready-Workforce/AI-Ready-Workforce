"""Real mutation effects and stored legacy receipts for workspace tests."""

from datetime import datetime, timezone
from uuid import uuid4

from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_change_compilers import CompiledCandidateWorkspaceChangeSet
from app.services.candidate_workspace_tool_invocations import (
    changeset_id_for_invocation,
    complete_changeset_tool_invocation,
)
from app.repositories.runtime import session_repository
from app.repositories.store import store


def seed_requested_tool_invocation(**request):
    """Seed a pre-atomic receipt for fixtures that supply their own event history."""
    now = datetime.now(timezone.utc)
    invocation_id = request["invocation_id"]
    store.candidate_workspace_tool_invocations[invocation_id] = {
        **request, "status": "requested", "result": None, "result_sha256": None,
        "error_code": None, "created_at": now, "updated_at": now, "completed_at": None,
    }
    return store.candidate_workspace_tool_invocations[invocation_id]


def complete_workspace_changeset(
    *, session_id, summary, rationale, operations, supersede_pending=False, request_message_id=None
):
    compiled = CompiledCandidateWorkspaceChangeSet(
        summary=summary,
        rationale=rationale,
        operations=tuple(operations),
        supersede_pending=supersede_pending,
    )
    return _complete(session_id, "write", {}, compiled, request_message_id=request_message_id)


def _complete(session_id, tool_name, arguments, compiled, *, request_message_id=None):
    invocation = seed_requested_tool_invocation(
        invocation_id=str(uuid4()),
        tenant_id=store.sessions[session_id]["tenant_id"],
        session_id=session_id,
        assistant_turn_id=str(uuid4()),
        request_message_id=request_message_id or str(uuid4()),
        step_index=0,
        provider_tool_call_id=str(uuid4()),
        tool_name=tool_name,
        arguments=arguments,
    )
    terminal = None
    if request_message_id is not None:
        payload = {
            key: invocation[key]
            for key in (
                "assistant_turn_id",
                "request_message_id",
                "provider_tool_call_id",
                "step_index",
                "tool_name",
            )
        }
        payload["assistant_tool_invocation_id"] = invocation["invocation_id"]
        session_repository.append_events(
            session_id,
            [
                {
                    "event_type": "assistant_turn_started",
                    "payload": {
                        **payload,
                        "candidate_id": store.sessions[session_id]["candidate_id"],
                    },
                },
                {"event_type": "assistant_workspace_tool_requested", "payload": payload},
            ],
            producer="assistant",
        )
        terminal = {
            "event_type": "assistant_turn_completed",
            "payload": {
                **payload,
                "outcome_kind": "change_set",
                "changeset_id": changeset_id_for_invocation(invocation["invocation_id"]),
            },
        }
    result = complete_changeset_tool_invocation(invocation, compiled, 12, turn_completed_event=terminal)
    return workspace_service.get_changeset(result["result"]["changeset_id"])


def seed_legacy_workspace_changeset(
    *, session_id, summary, rationale, operations, status="pending", supersede_pending=False
):
    """Seed historical rows directly; removed decision routes cannot create them."""
    changeset_id = str(uuid4())
    supersedes = None
    if supersede_pending:
        for old in store.candidate_workspace_change_sets.values():
            if old["session_id"] == session_id and old["status"] == "pending":
                supersedes = old["changeset_id"]
                old["status"] = "superseded"
                store.candidate_workspace_change_sets[supersedes] = old
                session_repository.append_events(
                    session_id,
                    [
                        {
                            "event_type": "changeset_superseded",
                            "payload": {"changeset_id": supersedes, "superseded_by_changeset_id": changeset_id},
                        }
                    ],
                    producer="assistant_changeset",
                )
    now = datetime.now(timezone.utc)
    row = {
        "changeset_id": changeset_id,
        "tenant_id": store.sessions[session_id]["tenant_id"],
        "session_id": session_id,
        "status": status,
        "summary": summary,
        "rationale": rationale,
        "operations": operations,
        "created_by_actor": "assistant",
        "supersedes_changeset_id": supersedes,
        "apply_error_code": None,
        "created_at": now,
        "decided_at": None,
        "applied_at": None,
    }
    store.candidate_workspace_change_sets[changeset_id] = row
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "changeset_created",
                "payload": {
                    "changeset_id": changeset_id,
                    "summary": summary,
                    "status": "pending",
                    "operation_count": len(operations),
                    "supersedes_changeset_id": supersedes,
                },
            }
        ],
        producer="assistant_changeset",
    )
    return store.candidate_workspace_change_sets[changeset_id]


def set_legacy_changeset_status(changeset_id, status, *, error_code=None):
    row = store.candidate_workspace_change_sets[changeset_id]
    row.update(status=status, decided_at=datetime.now(timezone.utc), apply_error_code=error_code)
    if status == "applied":
        row["applied_at"] = datetime.now(timezone.utc)
    store.candidate_workspace_change_sets[changeset_id] = row
    session_repository.append_events(
        row["session_id"],
        [
            {
                "event_type": f"changeset_{status}",
                "payload": {
                    "changeset_id": changeset_id,
                    "summary": row["summary"],
                    "status": status,
                    "operation_count": len(row["operations"]),
                    "supersedes_changeset_id": row["supersedes_changeset_id"],
                    **({"apply_error_code": error_code} if error_code else {}),
                },
            }
        ],
        producer="candidate_workspace_system"
        if status in {"applied", "apply_failed", "staled"}
        else "candidate_workspace",
    )
    return store.candidate_workspace_change_sets[changeset_id]
