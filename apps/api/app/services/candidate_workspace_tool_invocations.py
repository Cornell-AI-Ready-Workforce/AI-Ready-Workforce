from __future__ import annotations

import base64
import binascii
import hashlib
import logging
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Callable
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy.exc import SQLAlchemyError

from app.events.envelope import EventStreamConflict, StreamEvent
from app.providers.contracts import AssistantToolExchange
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceToolEffectError
from app.content.candidate_workspace_identity import canonical_tool_result, tool_result_sha256
from app.repositories.store import store

if TYPE_CHECKING:
    from app.services.candidate_workspace_change_compilers import (
        CompiledCandidateWorkspaceChangeSet,
    )


logger = logging.getLogger(__name__)


class CandidateWorkspaceToolInvocationError(ValueError):
    pass


MAX_PERSISTED_TOOL_RESULT_BYTES = 32_000
MAX_COMPACT_STREAM_BYTES = 2_048
MAX_COMPACT_ERROR_BYTES = 1_024


def _compact_text(value: Any, *, max_bytes: int) -> tuple[str | None, bool]:
    if value is None:
        return None, False
    text = value if isinstance(value, str) else str(value)
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text, False
    return encoded[:max_bytes].decode("utf-8", errors="ignore"), True


def _shell_output_path(value: Any) -> str:
    if not isinstance(value, str) or value != value.strip() or not value:
        raise CandidateWorkspaceToolInvocationError("shell_executor_invalid_result")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or len(value) > 256
        or "\\" in value
        or any(part in {"", ".", ".."} for part in value.split("/"))
    ):
        raise CandidateWorkspaceToolInvocationError("shell_executor_invalid_result")
    return value


def complete_shell_tool_invocation(
    invocation_row: dict[str, Any],
    raw_result: dict[str, Any],
) -> dict[str, Any]:
    """Atomically stage shell files and complete their invocation receipt."""
    if not isinstance(invocation_row, dict) or not isinstance(raw_result, dict):
        raise CandidateWorkspaceToolInvocationError("assistant_turn_state_malformed")
    if invocation_row.get("tool_name") != "shell":
        raise CandidateWorkspaceToolInvocationError("assistant_turn_state_malformed")
    generated_files = raw_result.get("generated_files")
    if not isinstance(generated_files, list):
        raise CandidateWorkspaceToolInvocationError("shell_executor_invalid_result")

    normalized_files: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    for generated in generated_files:
        if not isinstance(generated, dict):
            raise CandidateWorkspaceToolInvocationError("shell_executor_invalid_result")
        path = _shell_output_path(generated.get("path"))
        if path in seen_paths:
            raise CandidateWorkspaceToolInvocationError("shell_executor_invalid_result")
        seen_paths.add(path)
        encoded_content = generated.get("content_base64")
        digest = generated.get("sha256")
        size_bytes = generated.get("size_bytes")
        if (
            not isinstance(encoded_content, str)
            or not isinstance(digest, str)
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
            or isinstance(size_bytes, bool)
            or not isinstance(size_bytes, int)
            or size_bytes < 0
        ):
            raise CandidateWorkspaceToolInvocationError("shell_executor_invalid_result")
        try:
            decoded = base64.b64decode(encoded_content, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise CandidateWorkspaceToolInvocationError(
                "shell_executor_invalid_result"
            ) from exc
        if len(decoded) != size_bytes or hashlib.sha256(decoded).hexdigest() != digest:
            raise CandidateWorkspaceToolInvocationError("shell_executor_invalid_result")
        staged_output_id = str(
            uuid5(
                NAMESPACE_URL,
                f"aiw:candidate-workspace-shell-output:{invocation_row.get('invocation_id')}:{path}",
            )
        )
        normalized_files.append(
            {
                "staged_output_id": staged_output_id,
                "path": path,
                "sha256": digest,
                "size_bytes": size_bytes,
                "content_base64": encoded_content,
            }
        )
    normalized_files.sort(key=lambda item: item["path"])

    staged_outputs = [
        {
            "staged_output_id": item["staged_output_id"],
            "tenant_id": invocation_row.get("tenant_id"),
            "session_id": invocation_row.get("session_id"),
            "output_type": "assistant_shell_file",
            "content": {
                "encoding": "base64",
                "data": item["content_base64"],
            },
            "metadata": {
                "path": item["path"],
                "sha256": item["sha256"],
                "size_bytes": item["size_bytes"],
                "source_tool": "shell",
            },
            "created_by_actor": "assistant",
        }
        for item in normalized_files
    ]
    stdout, stdout_capped = _compact_text(
        raw_result.get("stdout"),
        max_bytes=MAX_COMPACT_STREAM_BYTES,
    )
    stderr, stderr_capped = _compact_text(
        raw_result.get("stderr"),
        max_bytes=MAX_COMPACT_STREAM_BYTES,
    )
    error, error_capped = _compact_text(
        raw_result.get("error"),
        max_bytes=MAX_COMPACT_ERROR_BYTES,
    )
    result = {
        "ok": raw_result.get("ok"),
        "exit_code": raw_result.get("exit_code"),
        "stdout": stdout,
        "stderr": stderr,
        "stdout_truncated": bool(raw_result.get("stdout_truncated")) or stdout_capped,
        "stderr_truncated": bool(raw_result.get("stderr_truncated")) or stderr_capped,
        "error": error,
        "error_truncated": error_capped,
        "runtime_ms": raw_result.get("runtime_ms"),
        "runtime_backend": raw_result.get("runtime_backend"),
        "generated_file_count": len(normalized_files),
        "staged_outputs": [
            {
                "staged_output_id": item["staged_output_id"],
                "path": item["path"],
                "sha256": item["sha256"],
                "size_bytes": item["size_bytes"],
            }
            for item in normalized_files
        ],
    }
    if (
        len(canonical_tool_result(result).encode("utf-8"))
        >= MAX_PERSISTED_TOOL_RESULT_BYTES
    ):
        raise CandidateWorkspaceToolInvocationError(
            "assistant_workspace_tool_result_too_large"
        )
    try:
        return store.complete_candidate_workspace_shell_tool_invocation(
            invocation_row=deepcopy(invocation_row),
            staged_outputs=staged_outputs,
            result=result,
        )
    except CandidateWorkspaceToolEffectError as exc:
        raise CandidateWorkspaceToolInvocationError(str(exc)) from exc
    except EventStreamConflict as exc:
        raise CandidateWorkspaceToolInvocationError(
            "assistant_turn_state_malformed"
        ) from exc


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
