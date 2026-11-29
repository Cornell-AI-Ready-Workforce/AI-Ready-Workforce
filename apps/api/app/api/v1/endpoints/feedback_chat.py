from uuid import UUID

from fastapi import APIRouter, Depends

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.feedback_chat import FeedbackChatExchange, FeedbackChatRequest, FeedbackChatState
from app.services.feedback_chat import read_chat, read_chat_transcript, submit_message

router = APIRouter(tags=["feedback-chat"])


@router.get("/{session_id}/feedback-chat", response_model=FeedbackChatState)
def get_feedback_chat(session_id: UUID, user: UserContext = Depends(require_roles("candidate", "admin", "hiring_manager", "hiring_specialist"))):
    if user.role != "candidate":
        return read_chat_transcript(session_id=session_id, tenant_id=user.tenant_id)
    return read_chat(session_id=session_id, tenant_id=user.tenant_id, candidate_id=user.user_id)


@router.post("/{session_id}/feedback-chat/messages", response_model=FeedbackChatExchange, status_code=202)
def post_feedback_chat_message(session_id: UUID, payload: FeedbackChatRequest, user: UserContext = Depends(require_roles("candidate"))):
    return submit_message(session_id=session_id, tenant_id=user.tenant_id, candidate_id=user.user_id, text=payload.text)
