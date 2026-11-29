from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.services.candidate_session_access import (
    require_candidate_session_accessible,
    require_candidate_session_mutable,
)
from app.api.deps import (
    require_roles,
)
from app.core.security import UserContext
from app.schemas.contracts import AssistantFeedback, AssistantFeedbackRequest
from app.schemas.sessions import AssistantMessageRequest, AssistantResponse
from app.repositories.audit import audit
from app.services.assistant import complete_prepared_assistant_reply
from app.services.assistant_interaction import (
    prepare_assistant_interaction,
    record_assistant_text_outcome,
)
from app.services.memory import session_digest_service
from app.services.retired_score_guard import refuse_retired_session
from app.repositories.runtime import session_repository
from app.repositories.store import store

router = APIRouter(prefix="/v1/sessions", tags=["assistant"])


@router.post("/{session_id}/assistant/message", response_model=AssistantResponse)
def send_assistant_message(
    session_id: UUID,
    payload: AssistantMessageRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> AssistantResponse:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.candidate_id != user.user_id:
        raise HTTPException(status_code=403, detail="Forbidden")
    require_candidate_session_mutable(session)
    if (session.instrument_snapshot or {}).get("assistant_persona") == "generic_v3":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "detail": "Use the workspace assistant turn endpoint for this session.",
                "error_code": "assistant_persona_unsupported_endpoint",
            },
        )
    prepared = prepare_assistant_interaction(
        session_id=session_id,
        session=session,
        user=user,
        message=payload.message,
        stage_id=payload.stage_id,
        model_override=payload.model_override,
        reasoning_effort=payload.reasoning_effort,
        thinking_budget_tokens=payload.thinking_budget_tokens,
    )
    outcome = complete_prepared_assistant_reply(prepared.reply)
    record_assistant_text_outcome(prepared, outcome)
    return outcome.response


@router.post("/{session_id}/assistant/feedback", response_model=AssistantFeedback, status_code=status.HTTP_201_CREATED)
def submit_assistant_feedback(
    session_id: UUID,
    payload: AssistantFeedbackRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> AssistantFeedback:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if session.candidate_id != user.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    require_candidate_session_accessible(session)
    refuse_retired_session(session)

    feedback = AssistantFeedback(
        session_id=session_id,
        candidate_id=user.user_id,
        helpful=payload.helpful,
        confusion_tags=payload.confusion_tags,
        notes=payload.notes,
    )
    store.assistant_feedback[feedback.id] = {**feedback.model_dump(mode="json"), "tenant_id": user.tenant_id}
    session_digest_service.refresh(session_id, tenant_id=user.tenant_id, force=True)
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_feedback_rated",
                "payload": {"helpful": payload.helpful, "confusion_tags": payload.confusion_tags},
            }
        ], producer="assistant_feedback",
    )
    audit(
        user,
        "assistant_feedback",
        "session",
        str(session_id),
        {"helpful": payload.helpful, "confusion_tags": payload.confusion_tags},
    )
    return feedback
