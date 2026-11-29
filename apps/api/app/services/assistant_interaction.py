from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable
from uuid import UUID

from fastapi import HTTPException, status

from app.core.security import UserContext
from app.schemas.simulation import AssistantContextSnapshot
from app.schemas.memory import MemoryAssemblerRequest
from app.schemas.sessions import Session
from app.services.assessment_preflight import (
    require_assessment_preflight_acknowledgement,
)
from app.services.assistant import AssistantReplyOutcome, PreparedAssistantReply, prepare_assistant_reply
from app.services.assistant_context import (
    build_assistant_context_snapshot,
    candidate_visible_material_refs,
    render_assistant_context,
    render_visible_workspace_context,
    render_visible_workspace_manifest,
    session_template_id,
)
from app.repositories.audit import audit
from app.services.candidate_workspace import artifact_path, workspace_service
from app.services.context_injection import append_context_trace
from app.services.instrument_snapshot import require_instrument_snapshot
from app.services.memory import AssembledMemoryContext, memory_assembler, session_digest_service
from app.services.workspace_source_attachments import attached_source_ids
from app.repositories.runtime import session_repository


ALLOWED_ASSISTANT_MODES = frozenset(
    {
        "practice",
        "assessment",
        "assessment_no_ai",
        "assessment_ai_assisted",
    }
)

# Six fits both suggestion lists plus a couple of conversational messages and a
# downstream "fold in what you said" ask while staying inside the prompt budget.
_RECENT_EXCHANGE_LIMIT = 6
_RECENT_EXCHANGE_CHAR_BUDGET = 9_000


@dataclass(frozen=True)
class PreparedAssistantInteraction:
    session_id: UUID
    session: Session
    user: UserContext
    message: str
    assistant_mode: str
    assistant_context_snapshot: AssistantContextSnapshot
    assembled_memory: AssembledMemoryContext
    reply: PreparedAssistantReply
    history_truncated: bool = False


@dataclass(frozen=True)
class AssistantTurnCompletion:
    """The turn terminal to fuse atomically with an assistant reply persist.

    ``terminal_payload`` is the ``assistant_turn_completed`` payload minus
    ``assistant_message_id`` (filled with the freshly minted reply id).
    ``guard`` runs under the session row lock and vetoes the write (by raising)
    when a cancel marker for the turn has already committed, so the reply and
    its terminal land together or not at all.
    """

    terminal_payload: dict[str, Any]
    terminal_producer_event_id: str
    guard: Callable[[list[dict[str, Any]]], None]


def recent_assistant_exchanges(session_id: UUID) -> list[tuple[str, str]]:
    """Return retained candidate/assistant text pairs, oldest first."""

    exchanges: list[tuple[str, str]] = []
    spent = 0
    for event in reversed(session_repository.list_events(session_id)):
        if (
            len(exchanges) >= _RECENT_EXCHANGE_LIMIT
            or spent >= _RECENT_EXCHANGE_CHAR_BUDGET
        ):
            break
        if str(event.get("event_type")) != "assistant_message":
            continue
        event_payload = event.get("payload") or {}
        message = event_payload.get("message")
        reply = event_payload.get("reply")
        if not message or not reply:
            continue
        exchanges.append((str(message), str(reply)))
        spent += len(str(message)) + len(str(reply))
    exchanges.reverse()
    return exchanges


HISTORY_TRUNCATED_NOTE = "Earlier messages were cut from this history. Do not guess what they said."

def workspace_conversation(
    session_id: UUID, *, before_message_id: str | None = None,
) -> tuple[str, bool]:
    """Keep up to 24,000 characters, starting at a retained message's role label."""
    lines = []
    session = session_repository.get_session(session_id)
    items = workspace_service.conversation_items(str(session_id), tenant_id=session.tenant_id)["items"]
    for item in items:
        if item["kind"] == "change_set":
            change = item["changeset"]
            text = item.get("note") or change["summary"]
            lines.append(f"Assistant [status={change['status']}]: {text}")
        elif item["kind"] == "message":
            message = item["message"]
            if message["message_id"] == before_message_id:
                break
            if message.get("role") not in {"candidate", "assistant"}:
                continue
            role = "User" if message["role"] == "candidate" else "Assistant"
            lines.append(f"{role}: {message.get('body') or ''}")
    history = "\n".join(lines)
    cut = max(0, len(history) - 24_000)
    start = 0
    # Use actual message boundaries, not role-like text inside a message body.
    for line in lines:
        if start >= cut:
            break
        start += len(line) + 1
    if cut and start >= len(history):
        role, _, body = lines[-1].partition(": ")
        label = f"{role}: "
        return label + body[-(24_000 - len(label)):], True
    return history[start:], bool(cut)


def _block_disabled_assistant_mode(
    *,
    session_id: UUID,
    user: UserContext,
    assistant_mode: str,
) -> None:
    blocked_payload = {
        "allowed": False,
        "policy_reason": "assistant_disabled_for_mode",
        "policy_decision_code": "blocked_mode_disabled",
        "policy_version": None,
        "blocked_rule_id": "assessment_no_ai",
        "assistant_mode": assistant_mode,
    }
    session_repository.append_events(
        session_id,
        [{"event_type": "assistant_blocked", "payload": blocked_payload}],
        producer="assistant",
    )
    append_context_trace(
        session_id=session_id,
        tenant_id=user.tenant_id,
        agent_type="assistant",
        actor_role=user.role,
        mode=assistant_mode,
        context_keys=["case_scenario", "policy_constraints", "assistant_policy"],
        policy_version=None,
    )
    audit(
        user,
        "assistant_message",
        "session",
        str(session_id),
        blocked_payload,
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="assistant is disabled in assessment_no_ai mode",
    )


def open_artifact_line(path: str, *, generic_v3: bool = True) -> str:
    return f"{'User' if generic_v3 else 'Candidate'} currently has {path} open."


def prepare_assistant_interaction(
    *,
    session_id: UUID,
    session: Session,
    user: UserContext,
    message: str,
    request_message_metadata: dict[str, Any] | None = None,
    stage_id: str | None = None,
    model_override: str | None = None,
    reasoning_effort: str | None = None,
    thinking_budget_tokens: int | None = None,
    max_retries: int | None = None,
    request_timeout_seconds: float | None = None,
    purpose: str = "assistant_hint",
    request_message_id: str | None = None,
) -> PreparedAssistantInteraction:
    require_assessment_preflight_acknowledgement(session_id, session)
    instrument = require_instrument_snapshot(session.instrument_snapshot)
    generic_v3 = (purpose == "candidate_workspace_assistant_turn"
                  and instrument.get("assistant_persona") == "generic_v3")
    case_payload = instrument.get("case")
    if not isinstance(case_payload, dict):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="session_instrument_snapshot_malformed:case",
        )

    assistant_mode = str(session.policy.get("assistant_mode", "assessment")).strip().lower()
    if assistant_mode not in ALLOWED_ASSISTANT_MODES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invalid session assistant_mode policy",
        )
    if assistant_mode == "assessment_no_ai":
        _block_disabled_assistant_mode(
            session_id=session_id,
            user=user,
            assistant_mode=assistant_mode,
        )
    assistant_engine_mode = (
        assistant_mode
        if assistant_mode in {"practice", "assessment_ai_assisted"}
        else "assessment"
    )
    try:
        assistant_context_snapshot = build_assistant_context_snapshot(
            session_id,
            tenant_id=user.tenant_id,
            current_stage_id_override=stage_id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid assistant stage_id for this session: {stage_id}",
        ) from exc

    if purpose == "candidate_workspace_assistant_turn":
        assistant_context_snapshot = assistant_context_snapshot.model_copy(
            update={
                "material_refs": candidate_visible_material_refs(session),
            }
        )
    if generic_v3:
        simulation_context = ""
        assembled = AssembledMemoryContext("", [], [], {}, message, 0)
        fallback_context = ""
    else:
        simulation_context = render_assistant_context(assistant_context_snapshot)
        session_digest_service.refresh(session_id, tenant_id=user.tenant_id, force=False)
        assembled = memory_assembler.assemble(
            MemoryAssemblerRequest(
                tenant_id=user.tenant_id,
                actor_role=user.role,
                consumer="assistant",
                query_text=message,
                session_id=session_id,
            )
        )
        fallback_context = str(case_payload.get("scenario") or "")
    workspace_artifacts = workspace_service.list_artifacts(str(session_id))
    visible_workspace_context = (
        render_visible_workspace_manifest(workspace_artifacts, assistant_persona="generic_v3" if generic_v3 else None)
        if purpose == "candidate_workspace_assistant_turn"
        else render_visible_workspace_context(workspace_artifacts)
    )
    open_artifact_path = (
        request_message_metadata.get("open_artifact_path")
        if isinstance(request_message_metadata, dict)
        else None
    )
    # The open file is named to the Assistant unless it is a source the participant has not attached (L346).
    if (
        isinstance(open_artifact_path, str)
        and open_artifact_path
        and any(
            artifact_path(artifact) == open_artifact_path
            and (
                artifact["status"] != "source"
                or (
                    bool(request_message_id)
                    and str(artifact["artifact_id"]) in attached_source_ids(str(session_id), str(request_message_id))
                )
            )
            for artifact in workspace_artifacts
        )
    ):
        visible_workspace_context = (
            f"{open_artifact_line(open_artifact_path, generic_v3=generic_v3)}\n"
            f"{visible_workspace_context}"
        )
    context = "\n\n".join(
        part
        for part in [
            visible_workspace_context,
            simulation_context,
            assembled.context_text or fallback_context,
        ]
        if part
    )
    conversation, history_truncated = (
        workspace_conversation(session_id, before_message_id=request_message_id)
        if generic_v3 else ("", False)
    )
    if history_truncated:
        conversation = HISTORY_TRUNCATED_NOTE + "\n" + conversation
    prepared_reply = prepare_assistant_reply(
        message,
        context,
        mode=assistant_engine_mode,
        model_override=model_override,
        reasoning_effort=reasoning_effort,
        thinking_budget_tokens=thinking_budget_tokens,
        max_retries=max_retries,
        request_timeout_seconds=request_timeout_seconds,
        tenant_id=user.tenant_id,
        session_id=str(session_id),
        purpose=purpose,
        template_id=session_template_id(session),
        recent_exchanges=() if generic_v3 else recent_assistant_exchanges(session_id),
        assistant_persona="generic_v3" if generic_v3 else None,
        company=instrument["attempt"].get("company") if generic_v3 else None,
        conversation=conversation,
    )
    return PreparedAssistantInteraction(
        session_id=session_id,
        session=session,
        user=user,
        message=message,
        assistant_mode=assistant_mode,
        assistant_context_snapshot=assistant_context_snapshot,
        assembled_memory=assembled,
        reply=prepared_reply,
        history_truncated=history_truncated,
    )


def _assistant_event_payload(
    prepared: PreparedAssistantInteraction,
    outcome: AssistantReplyOutcome,
) -> dict[str, Any]:
    response = outcome.response
    snapshot = prepared.assistant_context_snapshot
    payload: dict[str, Any] = {
        "allowed": response.allowed,
        "policy_reason": response.policy_reason,
        "policy_decision_code": response.policy_decision_code,
        "policy_version": response.policy_version,
        "blocked_rule_id": response.blocked_rule_id,
        "assistant_mode": prepared.assistant_mode,
        "current_stage_id": snapshot.current_stage_id,
        "missing_expected_events": snapshot.missing_expected_events,
        "stage_refs": [item.model_dump(mode="json") for item in snapshot.stage_refs],
        "missing_expected_event_refs": [
            item.model_dump(mode="json")
            for item in snapshot.missing_expected_event_refs
        ],
    }
    if bool(prepared.session.policy.get("raw_content_opt_in", False)):
        payload["message"] = prepared.message[:4000]
        payload["reply"] = response.response[:4000]
        if len(prepared.message) > 4000:
            payload["message_truncated"] = True
        if len(response.response) > 4000:
            payload["reply_truncated"] = True
    if outcome.suggestion_manifest is not None:
        payload["suggestion_manifest"] = outcome.suggestion_manifest
        items = outcome.suggestion_manifest.get("items")
        payload["suggestion_unsupported_count"] = sum(
            1
            for item in (items if isinstance(items, list) else [])
            if isinstance(item, dict) and item.get("supported") is False
        )
    elif outcome.suggestion_manifest_error is not None:
        payload["suggestion_manifest_error"] = outcome.suggestion_manifest_error
    return payload


def record_assistant_interaction_trace(
    prepared: PreparedAssistantInteraction,
    *,
    policy_version: str | None,
) -> None:
    snapshot = prepared.assistant_context_snapshot
    assembled = prepared.assembled_memory
    append_context_trace(
        session_id=prepared.session_id,
        tenant_id=prepared.user.tenant_id,
        agent_type="assistant",
        actor_role=prepared.user.role,
        mode=prepared.assistant_mode,
        context_keys=[
            *snapshot.context_keys,
            "workspace_artifacts",
            "org_memory",
            "content_memory",
            "episode_memory",
        ],
        policy_version=policy_version,
        memory_entry_ids=assembled.memory_entry_ids,
        chunk_ids=assembled.chunk_ids,
        ranking_features=assembled.ranking_features,
        query_text=assembled.query_text,
        token_budget=assembled.token_budget,
    )


def record_assistant_text_outcome(
    prepared: PreparedAssistantInteraction,
    outcome: AssistantReplyOutcome,
    *,
    workspace_message_metadata: dict[str, Any] | None = None,
    persist_workspace_message: bool = True,
    turn_completion: AssistantTurnCompletion | None = None,
) -> dict[str, Any] | None:
    response = outcome.response
    assistant_event_payload = _assistant_event_payload(prepared, outcome)
    if isinstance(workspace_message_metadata, dict):
        request_message_id = workspace_message_metadata.get("request_message_id")
        if isinstance(request_message_id, str) and request_message_id:
            assistant_event_payload["request_message_id"] = request_message_id
    assistant_events = [
        {
            "event_type": "assistant_message" if response.allowed else "assistant_blocked",
            "payload": assistant_event_payload,
        }
    ]
    if not response.allowed:
        assistant_events.append(
            {
                "event_type": "ai_boundary_attempt",
                "payload": {
                    "source": "assistant",
                    "blocked_rule_id": response.blocked_rule_id,
                    "policy_decision_code": response.policy_decision_code,
                    "policy_version": response.policy_version,
                    "assistant_mode": prepared.assistant_mode,
                    "current_stage_id": prepared.assistant_context_snapshot.current_stage_id,
                },
            }
        )

    persist_reply = (
        persist_workspace_message
        and response.allowed
        and bool(str(response.response or "").strip())
    )
    if turn_completion is not None and persist_reply:
        # Fuse the reply evidence, message row, its appended event, and the
        # turn terminal into one guarded transaction. A cancel racing the
        # persist vetoes the whole batch (raising through this call), so the
        # reply never orphans ahead of the cancelled outcome.
        workspace_message = workspace_service.append_assistant_reply_with_completion(
            session_id=str(prepared.session_id),
            body=response.response,
            metadata=workspace_message_metadata or {},
            assistant_evidence_event=assistant_events[0],
            terminal_payload=turn_completion.terminal_payload,
            terminal_producer_event_id=turn_completion.terminal_producer_event_id,
            guard=turn_completion.guard,
        )
    else:
        session_repository.append_events(
            prepared.session_id,
            assistant_events,
            producer="assistant",
        )
        workspace_message = None
        if persist_reply:
            workspace_message = workspace_service.append_message(
                session_id=str(prepared.session_id),
                role="assistant",
                body=response.response,
                created_by_actor="assistant",
                metadata=workspace_message_metadata,
            )

    record_assistant_interaction_trace(
        prepared,
        policy_version=response.policy_version,
    )
    audit(
        prepared.user,
        "assistant_message",
        "session",
        str(prepared.session_id),
        {
            "allowed": response.allowed,
            "policy_version": response.policy_version,
            "policy_decision_code": response.policy_decision_code,
            "blocked_rule_id": response.blocked_rule_id,
            "assistant_mode": prepared.assistant_mode,
        },
    )
    return workspace_message


def record_assistant_tool_outcome(
    prepared: PreparedAssistantInteraction,
    *,
    audit_action: str,
    audit_metadata: dict[str, Any],
) -> None:
    """Record governed non-text work without fabricating a chat message event."""

    record_assistant_interaction_trace(
        prepared,
        policy_version=prepared.reply.policy_version,
    )
    audit(
        prepared.user,
        audit_action,
        "session",
        str(prepared.session_id),
        {
            **audit_metadata,
            "assistant_mode": prepared.assistant_mode,
            "policy_version": prepared.reply.policy_version,
        },
    )
