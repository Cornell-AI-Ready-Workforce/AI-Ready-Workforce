from __future__ import annotations

import logging
import re
from time import monotonic
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.database_errors import database_failure
from app.core.security import UserContext
from app.services.assistant_interaction import (
    AssistantTurnCompletion,
    prepare_assistant_interaction,
    record_assistant_text_outcome,
    record_assistant_tool_outcome,
)
from app.core.workspace_errors import WorkspaceConflictError
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_tool_invocations import (
    CandidateWorkspaceToolInvocationError,
)
from app.repositories.runtime import session_repository
from app.services.candidate_workspace_turn.edit_conflict import event_positions
from app.services.candidate_workspace_turn.errors import (
    CandidateWorkspaceAssistantTurnError,
    _AssistantTurnCancelled,
    _RecordedCandidateWorkspaceAssistantTurnError,
)
from app.services.candidate_workspace_turn.events import (
    _append_event,
    _persona_event_fields,
    _reject_append_if_cancelled,
)
from app.services.candidate_workspace_turn.lifecycle import (
    _assistant_retry_turn_id,
    _guard_assistant_turn_start,
    _original_assistant_turn_id,
    _reject_start_if_other_turn_active,
    _require_failed_turn_for_retry,
    _require_request_message,
    record_turn_lease_lost,
)
from app.services.candidate_workspace_turn.loop import _run_tool_steps
from app.services.candidate_workspace_turn.prompt import _assistant_request_content
from app.services.candidate_workspace_turn.replay import _existing_outcome
from app.services.candidate_workspace_turn.replies import _finalize_text_reply
from app.services.candidate_workspace_turn.resume import _AssistantTurnResumeState
from app.services.candidate_workspace_turn.start_signal import notify_turn_started
from app.services.candidate_workspace_turn.turn_lease import TurnLease

logger = logging.getLogger(__name__)


def run_candidate_workspace_assistant_turn(
    *,
    session_id: UUID,
    user: UserContext,
    request_message_id: str,
    retry_of_assistant_turn_id: str | None = None,
    request_received_at: float | None = None,
) -> dict[str, Any]:
    with TurnLease() as lease:
        return _run_turn(
            session_id=session_id,
            user=user,
            request_message_id=request_message_id,
            retry_of_assistant_turn_id=retry_of_assistant_turn_id,
            request_received_at=request_received_at,
            lease=lease,
        )


def _run_turn(
    *,
    session_id: UUID,
    user: UserContext,
    request_message_id: str,
    retry_of_assistant_turn_id: str | None,
    request_received_at: float | None,
    lease: TurnLease,
) -> dict[str, Any]:
    turn_started = monotonic() if request_received_at is None else request_received_at
    # Retries end by the request timeout after the start; the stale window adds executor + 15 s after that.
    turn_deadline = turn_started + get_settings().assistant_turn_request_timeout_seconds
    session, request_message = _require_request_message(
        session_id=session_id,
        tenant_id=user.tenant_id,
        candidate_id=user.user_id,
        request_message_id=request_message_id,
    )
    start_events = session_repository.list_events(session_id)
    turn_id = _original_assistant_turn_id(session_id, request_message_id, start_events)
    retry_event_payload: dict[str, Any] | None = None
    if retry_of_assistant_turn_id is not None:
        _require_failed_turn_for_retry(
            session_id=session_id,
            request_message_id=request_message_id,
            candidate_id=user.user_id,
            retry_of_assistant_turn_id=retry_of_assistant_turn_id,
        )
        turn_id = _assistant_retry_turn_id(
            session_id,
            request_message_id,
            retry_of_assistant_turn_id,
        )
        retry_event_payload = {
            "actor_type": "candidate",
            "assistant_turn_id": turn_id,
            "candidate_id": user.user_id,
            "request_message_id": request_message_id,
            "retry_of_assistant_turn_id": retry_of_assistant_turn_id,
        }

    try:
        existing = _existing_outcome(
            session_id=session_id,
            tenant_id=user.tenant_id,
            request_message_id=request_message_id,
            turn_id=turn_id,
            events=start_events if retry_event_payload is None else None,
        )
    except CandidateWorkspaceAssistantTurnError as exc:
        if retry_of_assistant_turn_id is not None or str(exc) != "assistant_turn_orphaned":
            raise
        # A transport retry still posts the original message ID. Claim the
        # normal failed-turn retry, with its own start and single retry slot.
        return _run_turn(
            session_id=session_id,
            user=user,
            request_message_id=request_message_id,
            retry_of_assistant_turn_id=turn_id,
            request_received_at=turn_started,
            lease=lease,
        )
    resume_state = (
        existing if isinstance(existing, _AssistantTurnResumeState) else None
    )
    if isinstance(existing, dict):
        return existing

    def hold_lease() -> None:
        lease.hold(turn_id, record_loss=lambda: record_turn_lease_lost(
            session_id, turn_id=turn_id, request_message_id=request_message_id,
        ))

    if resume_state is not None:
        hold_lease()

    positions = event_positions(start_events)
    del start_events
    if resume_state is not None and resume_state.turn_id != turn_id:
        raise CandidateWorkspaceAssistantTurnError(
            "assistant_turn_state_malformed"
        )
    assistant_persona = (session.instrument_snapshot or {}).get("assistant_persona")
    base_event_payload = {
        **_persona_event_fields(session),
        "actor_type": "assistant",
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
    }
    terminal_event_id = f"assistant-turn-terminal:{turn_id}"
    cancelled_result = {"kind": "cancelled", "turn_id": turn_id}

    def log_turn_error(message: str, exc: Exception) -> None:
        sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
        if not isinstance(sqlstate, str) or not re.fullmatch(r"[0-9A-Z]{5}", sqlstate):
            sqlstate = "unknown"
        logger.error(
            "%s exception_class=%s sqlstate=%s",
            message,
            type(exc).__name__,
            sqlstate,
            extra={
                "tenant_id": user.tenant_id,
                "session_id": str(session_id),
            },
        )

    def append_turn_terminal(
        event_type: str,
        payload: dict[str, Any],
        *,
        producer_event_id: str = terminal_event_id,
    ) -> dict[str, Any] | None:
        """Append this turn's terminal under the seam's cancel guard.

        Returns the cancelled outcome when a concurrently committed cancel
        marker vetoes the terminal (the caller returns it instead of the
        completion or failure); returns ``None`` once the terminal is written.
        """
        try:
            _append_event(
                session_id,
                event_type,
                payload,
                producer_event_id=producer_event_id,
            )
        except _AssistantTurnCancelled:
            return cancelled_result
        return None

    def check_cancelled() -> None:
        stop = session_repository.assistant_turn_stop_state(
            session_id, turn_id=turn_id, request_message_id=request_message_id,
        )
        if stop == "cancelled":
            raise _AssistantTurnCancelled
        if stop == "assistant_turn_state_malformed":
            raise CandidateWorkspaceAssistantTurnError(stop)
        if stop is not None:
            raise _RecordedCandidateWorkspaceAssistantTurnError(stop)

    def remaining_seconds() -> float:
        try:
            check_cancelled()
        except (_AssistantTurnCancelled, _RecordedCandidateWorkspaceAssistantTurnError):
            return 0.0
        return turn_deadline - monotonic()

    def claim_started_turn() -> dict[str, Any] | None:
        _guard_assistant_turn_start(session_id)
        hold_lease()
        retry_events = [] if retry_event_payload is None else [{
            "event_type": "assistant_turn_retry_requested",
            "payload": {**base_event_payload, **retry_event_payload},
            "producer_event_id": f"assistant-turn-retry-requested:{turn_id}",
        }]
        try:
            # One locked batch: a refused start leaves no retry claim behind.
            # The retry claim is always present before its start, so 0 means
            # the start already existed.
            claimed = session_repository.append_events(
                session_id,
                [*retry_events, {
                    "event_type": "assistant_turn_started",
                    "payload": {**base_event_payload, "candidate_id": user.user_id},
                    "producer_event_id": f"assistant-turn-start:{turn_id}",
                }],
                producer="assistant",
                guard=_reject_start_if_other_turn_active(
                    turn_id=turn_id,
                    request_message_id=request_message_id,
                ),
            )
        except _AssistantTurnCancelled:
            if retry_events:
                # A pre-start cancel keeps the retry claim, so the cancelled
                # retry turn is not offered again.
                session_repository.append_events(
                    session_id, retry_events, producer="assistant"
                )
            return cancelled_result
        if claimed == 0:
            existing = _existing_outcome(
                session_id=session_id,
                tenant_id=user.tenant_id,
                request_message_id=request_message_id,
                turn_id=turn_id,
            )
            if isinstance(existing, dict):
                return existing
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_in_progress"
            )
        return None

    try:
        bound_context = workspace_service.resolve_bound_message_context(
            session_id=str(session_id),
            tenant_id=user.tenant_id,
            request_message_id=request_message_id,
        )
    except WorkspaceConflictError as exc:
        raise CandidateWorkspaceAssistantTurnError(str(exc)) from exc

    try:
        prepared = prepare_assistant_interaction(
            session_id=session_id,
            session=session,
            user=user,
            message=_assistant_request_content(
                request_message=request_message,
                session_id=session_id,
                tenant_id=user.tenant_id,
                bound_context_prompt=bound_context["prompt_text"],
                assistant_persona=assistant_persona,
            ),
            request_message_id=request_message_id,
            request_message_metadata=(
                request_message["metadata"]
                if isinstance(request_message.get("metadata"), dict)
                else None
            ),
            purpose="candidate_workspace_assistant_turn",
            max_retries=0,
            request_timeout_seconds=get_settings().assistant_turn_request_timeout_seconds,
        )
    except HTTPException:
        if resume_state is None:
            raise
        error_code = "assistant_turn_precondition_failed"
        cancelled = append_turn_terminal(
            "assistant_turn_failed",
            {**base_event_payload, "error_code": error_code},
        )
        if cancelled is not None:
            return cancelled
        raise CandidateWorkspaceAssistantTurnError(error_code)
    except Exception as exc:
        if isinstance(exc, WorkspaceConflictError):
            error_code = "assistant_turn_history_invalid"
        elif isinstance(exc, CandidateWorkspaceAssistantTurnError):
            error_code = str(exc).partition(":")[0]
        else:
            error_code = "assistant_turn_provider_unavailable"
        log_turn_error("candidate workspace assistant provider setup failed", exc)
        try:
            if resume_state is None:
                existing_outcome = claim_started_turn()
                if existing_outcome is not None:
                    return existing_outcome
            cancelled = append_turn_terminal(
                "assistant_turn_failed",
                {**base_event_payload, "error_code": error_code},
            )
            if cancelled is not None:
                return cancelled
        except CandidateWorkspaceAssistantTurnError:
            raise
        except Exception as failure_exc:
            log_turn_error("candidate workspace assistant failure recording failed", failure_exc)
        if database_failure(exc) is not None:
            raise exc
        raise CandidateWorkspaceAssistantTurnError(error_code) from exc

    if resume_state is None:
        existing_outcome = claim_started_turn()
        if existing_outcome is not None:
            return existing_outcome
    notify_turn_started(turn_id)

    # Keep claim payloads identical on the setup-failure path, which has no prepared history.
    base_event_payload.update(_persona_event_fields(session, history_truncated=prepared.history_truncated))

    if prepared.reply.immediate_outcome is not None:
        outcome = prepared.reply.immediate_outcome
        try:
            check_cancelled()
            message = record_assistant_text_outcome(
                prepared,
                outcome,
                workspace_message_metadata={
                    "assistant_turn_id": turn_id,
                    "request_message_id": request_message_id,
                },
                turn_completion=AssistantTurnCompletion(
                    terminal_payload={
                        **base_event_payload,
                        "outcome_kind": "assistant_message",
                    },
                    terminal_producer_event_id=terminal_event_id,
                    guard=_reject_append_if_cancelled(
                        turn_id=turn_id,
                        request_message_id=request_message_id,
                    ),
                ),
            )
        except _AssistantTurnCancelled:
            return cancelled_result
        if not outcome.response.allowed or message is None:
            error_code = "assistant_output_policy_violation"
            cancelled = append_turn_terminal(
                "assistant_turn_failed",
                {**base_event_payload, "error_code": error_code},
            )
            if cancelled is not None:
                return cancelled
            raise CandidateWorkspaceAssistantTurnError(error_code)
        return {"kind": "assistant_message", "message": message}

    if prepared.reply.provider is None or prepared.reply.prompt is None:
        error_code = "assistant_turn_provider_unavailable"
        cancelled = append_turn_terminal(
            "assistant_turn_failed",
            {**base_event_payload, "error_code": error_code},
        )
        if cancelled is not None:
            return cancelled
        raise CandidateWorkspaceAssistantTurnError(error_code)

    if bound_context["manifest"]:
        _append_event(
            session_id,
            "assistant_prompt_context_bound",
            {
                **base_event_payload,
                "context_item_ids": [
                    item["context_item_id"]
                    for item in bound_context["manifest"]
                ],
                "context_item_count": len(bound_context["manifest"]),
            },
            producer_event_id=f"assistant-prompt-context:{turn_id}",
        )

    try:
        model_result = _run_tool_steps(
            session_id=session_id,
            user=user,
            turn_id=turn_id,
            request_message_id=request_message_id,
            prepared=prepared,
            assistant_persona=assistant_persona,
            request_message=request_message,
            positions=positions,
            resume_state=resume_state,
            check_cancelled=check_cancelled,
            append_turn_terminal=append_turn_terminal,
            base_event_payload=base_event_payload,
            terminal_event_id=terminal_event_id,
            session=session,
            remaining_seconds=remaining_seconds,
        )
        if isinstance(model_result, dict):
            return model_result
        output = model_result.output
        visible_tool_names = model_result.visible_tool_names
        tool_history = model_result.tool_history
        prompt = model_result.prompt
        tool_definitions = model_result.tool_definitions
        step_context = model_result.step_context
        response_budget = model_result.response_budget
    except _AssistantTurnCancelled:
        return {"kind": "cancelled", "turn_id": turn_id}
    except (
        CandidateWorkspaceAssistantTurnError,
        CandidateWorkspaceToolInvocationError,
    ) as exc:
        error_code = str(exc).partition(":")[0] or "assistant_turn_failed"
        if not isinstance(
            exc,
            _RecordedCandidateWorkspaceAssistantTurnError,
        ):
            cancelled = append_turn_terminal(
                "assistant_turn_failed",
                {**base_event_payload, "error_code": error_code},
            )
            if cancelled is not None:
                return cancelled
        if isinstance(exc, CandidateWorkspaceAssistantTurnError):
            raise
        raise CandidateWorkspaceAssistantTurnError(error_code) from exc
    except Exception as exc:
        error_code = "assistant_turn_provider_unavailable"
        log_turn_error("candidate workspace assistant turn provider call failed", exc)
        try:
            try:
                check_cancelled()
            except _AssistantTurnCancelled:
                return cancelled_result
            except SQLAlchemyError as cancel_exc:
                log_turn_error("candidate workspace assistant cancel check failed", cancel_exc)
            record_assistant_tool_outcome(
                prepared,
                audit_action="assistant_workspace_turn",
                audit_metadata={
                    "outcome": "provider_failed",
                    "request_message_id": request_message_id,
                    "assistant_turn_id": turn_id,
                    "error_code": error_code,
                },
            )
            cancelled = append_turn_terminal(
                "assistant_turn_failed",
                {**base_event_payload, "error_code": error_code},
            )
            if cancelled is not None:
                return cancelled
        except CandidateWorkspaceAssistantTurnError:
            raise
        except Exception as failure_exc:
            log_turn_error("candidate workspace assistant failure recording failed", failure_exc)
        if database_failure(exc) is not None:
            raise exc
        raise CandidateWorkspaceAssistantTurnError(error_code) from exc

    return _finalize_text_reply(
        output=output,
        visible_tool_names=visible_tool_names,
        base_event_payload=base_event_payload,
        prepared=prepared,
        request_message_id=request_message_id,
        turn_id=turn_id,
        append_turn_terminal=append_turn_terminal,
        tool_history=tool_history,
        check_cancelled=check_cancelled,
        prompt=prompt,
        tool_definitions=tool_definitions,
        step_context=step_context,
        remaining_seconds=remaining_seconds,
        log_turn_error=log_turn_error,
        cancelled_result=cancelled_result,
        assistant_persona=assistant_persona,
        response_budget=response_budget,
        terminal_event_id=terminal_event_id,
    )
