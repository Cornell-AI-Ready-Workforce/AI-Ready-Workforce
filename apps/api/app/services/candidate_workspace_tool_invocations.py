from __future__ import annotations

import logging
from copy import deepcopy
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy.exc import SQLAlchemyError

from app.events.envelope import EventStreamConflict, StreamEvent
from app.providers.contracts import AssistantToolExchange
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceToolEffectError
from app.content.candidate_workspace_identity import tool_result_sha256
from app.repositories.store import store

if TYPE_CHECKING:
    from app.services.candidate_workspace_change_compilers import (
        CompiledCandidateWorkspaceChangeSet,
    )


logger = logging.getLogger(__name__)


class CandidateWorkspaceToolInvocationError(ValueError):
    pass


def changeset_id_for_invocation(invocation_id: Any) -> str:
    """Deterministic Change Set id for a mutation tool invocation."""
    return str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-changeset:{invocation_id}",
        )
    )


def complete_changeset_tool_invocation(
    invocation_row: dict[str, Any],
    compiled: CompiledCandidateWorkspaceChangeSet,
    instruction_length: int,
    *,
    note: str | None = None,
    turn_completed_event: dict[str, Any] | None = None,
    guard: Callable[[list[dict[str, Any]]], None] | None = None,
) -> dict[str, Any]:
    """Atomically apply a Change Set and complete its tool receipt.

    ``turn_completed_event`` and ``guard`` are forwarded to the store so the
    terminal ``assistant_turn_completed`` is written in the same transaction as
    the Change Set, under a cancel re-check held on the session row lock.
    """
    if (
        not isinstance(invocation_row, dict)
        or invocation_row.get("tool_name")
        not in {"edit", "patch", "prepare_changeset", "write"}
        or isinstance(instruction_length, bool)
        or not isinstance(instruction_length, int)
        or instruction_length < 0
    ):
        raise CandidateWorkspaceToolInvocationError("assistant_turn_state_malformed")
    try:
        summary = compiled.summary
        rationale = compiled.rationale
        operations = list(compiled.operations)
        supersede_pending = compiled.supersede_pending
        repairs = list(compiled.repairs)
    except AttributeError as exc:
        raise CandidateWorkspaceToolInvocationError(
            "assistant_turn_state_malformed"
        ) from exc
    if (
        not isinstance(summary, str)
        or not summary
        or not isinstance(rationale, str)
        or not rationale
        or not operations
        or any(not isinstance(operation, dict) for operation in operations)
        or not isinstance(supersede_pending, bool)
    ):
        raise CandidateWorkspaceToolInvocationError("assistant_turn_state_malformed")
    compiled_payload = {
        "summary": summary,
        "rationale": rationale,
        "operations": operations,
        "supersede_pending": supersede_pending,
    }
    changeset_id = changeset_id_for_invocation(invocation_row.get("invocation_id"))
    try:
        return store.complete_candidate_workspace_changeset_tool_invocation(
            invocation_row=deepcopy(invocation_row),
            changeset_id=changeset_id,
            summary=summary,
            rationale=rationale,
            operations=deepcopy(operations),
            supersede_pending=supersede_pending,
            instruction_length=instruction_length,
            compiled_sha256=tool_result_sha256(compiled_payload),
            **({"repairs": repairs} if repairs else {}),
            note=note,
            turn_completed_event=turn_completed_event,
            guard=guard,
        )
    except SQLAlchemyError as exc:
        constraint_name = getattr(
            getattr(getattr(exc, "orig", None), "diag", None), "constraint_name", None
        )
        logger.error(
            "changeset_persistence_failed exception_class=%s constraint_name=%s",
            type(exc).__name__,
            constraint_name,
        )
        raise CandidateWorkspaceToolInvocationError("changeset_persistence_failed") from exc
    except CandidateWorkspaceToolEffectError as exc:
        raise CandidateWorkspaceToolInvocationError(str(exc)) from exc
    except EventStreamConflict as exc:
        raise CandidateWorkspaceToolInvocationError(
            "assistant_turn_state_malformed"
        ) from exc


def fail_changeset_tool_invocation(
    invocation_row: dict[str, Any],
    *,
    error_code: str,
    instruction_length: int,
    turn_persona_payload: dict[str, Any],
    guard: Callable[[list[dict[str, Any]]], None] | None = None,
) -> dict[str, Any]:
    """Atomically persist a mutation failure receipt and its evidence chain.

    ``guard`` is forwarded to the store so the mutation-failure terminal is
    vetoed under the session row lock when a cancel marker was committed first.
    """
    if (
        not isinstance(invocation_row, dict)
        or invocation_row.get("tool_name") not in {"edit", "patch", "write"}
        or not isinstance(error_code, str)
        or not error_code
        or isinstance(instruction_length, bool)
        or not isinstance(instruction_length, int)
        or instruction_length < 0
    ):
        raise CandidateWorkspaceToolInvocationError(
            "assistant_turn_state_malformed"
        )
    try:
        return store.fail_candidate_workspace_changeset_tool_invocation(
            invocation_row=deepcopy(invocation_row),
            error_code=error_code,
            instruction_length=instruction_length,
            turn_persona_payload=turn_persona_payload,
            guard=guard,
        )
    except CandidateWorkspaceToolEffectError as exc:
        raise CandidateWorkspaceToolInvocationError(str(exc)) from exc
    except EventStreamConflict as exc:
        raise CandidateWorkspaceToolInvocationError(
            "assistant_turn_state_malformed"
        ) from exc


def list_turn_invocations(
    *,
    tenant_id: str,
    session_id: str,
    assistant_turn_id: str,
    request_message_id: str,
) -> list[dict[str, Any]]:
    rows = store.candidate_workspace_tool_invocations.values_where(
        tenant_id=tenant_id, session_id=session_id, assistant_turn_id=assistant_turn_id,
    )
    rows.sort(key=lambda row: int(row.get("step_index", -1)))
    if any(
        str(row.get("tenant_id")) != tenant_id
        or str(row.get("request_message_id")) != request_message_id
        or int(row.get("step_index", -1)) != index
        for index, row in enumerate(rows)
    ):
        raise CandidateWorkspaceToolInvocationError(
            "assistant_turn_state_malformed"
        )
    return rows


def request_tool_invocation(
    *,
    invocation_id: str,
    tenant_id: str,
    session_id: str,
    assistant_turn_id: str,
    request_message_id: str,
    step_index: int,
    provider_tool_call_id: str,
    tool_name: str,
    arguments: dict[str, Any],
    guard: Callable[[list[dict[str, Any]]], None] | None = None,
) -> dict[str, Any]:
    expected = {
        "tenant_id": tenant_id,
        "session_id": session_id,
        "assistant_turn_id": assistant_turn_id,
        "request_message_id": request_message_id,
        "step_index": step_index,
        "provider_tool_call_id": provider_tool_call_id,
        "tool_name": tool_name,
        "arguments": arguments,
    }
    now = datetime.now(timezone.utc)
    row = {
        "invocation_id": invocation_id,
        **expected,
        "status": "requested",
        "result": None,
        "result_sha256": None,
        "error_code": None,
        "created_at": now,
        "updated_at": now,
        "completed_at": None,
    }
    try:
        return store.request_candidate_workspace_tool_invocation(invocation_row=row, guard=guard)
    except (CandidateWorkspaceToolEffectError, EventStreamConflict) as exc:
        raise CandidateWorkspaceToolInvocationError("assistant_turn_state_malformed") from exc


def complete_tool_invocation(
    invocation_id: str,
    *,
    result: Any,
    preceding_events: list[StreamEvent] | None = None,
) -> dict[str, Any]:
    try:
        return store.finish_candidate_workspace_tool_invocation(
            invocation_id=invocation_id, status="completed", result=result,
            preceding_events=preceding_events or (),
        )
    except (CandidateWorkspaceToolEffectError, EventStreamConflict) as exc:
        raise CandidateWorkspaceToolInvocationError("assistant_turn_state_malformed") from exc


def fail_tool_invocation(
    invocation_id: str,
    *,
    error_code: str,
) -> dict[str, Any]:
    try:
        return store.finish_candidate_workspace_tool_invocation(
            invocation_id=invocation_id, status="failed", error_code=error_code,
        )
    except (CandidateWorkspaceToolEffectError, EventStreamConflict) as exc:
        raise CandidateWorkspaceToolInvocationError("assistant_turn_state_malformed") from exc


def invocation_exchange(row: dict[str, Any]) -> AssistantToolExchange:
    if row.get("status") != "completed" or row.get("result") is None:
        raise CandidateWorkspaceToolInvocationError(
            "assistant_turn_state_malformed"
        )
    if tool_result_sha256(row["result"]) != row.get("result_sha256"):
        raise CandidateWorkspaceToolInvocationError(
            "assistant_turn_state_malformed"
        )
    arguments = row.get("arguments")
    if not isinstance(arguments, dict):
        raise CandidateWorkspaceToolInvocationError(
            "assistant_turn_state_malformed"
        )
    return AssistantToolExchange(
        tool_call_id=str(row["provider_tool_call_id"]),
        tool_name=str(row["tool_name"]),
        arguments=arguments,
        output=row["result"],
    )
