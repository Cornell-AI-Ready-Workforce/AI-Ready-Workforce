from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from app.api.deps import require_roles
from app.api.post_submit_poll import poll_not_modified, read_poll_version, set_poll_etag
from app.core.security import UserContext
from app.schemas.feedback_chat import FeedbackChatExchange, FeedbackChatRequest, FeedbackChatState
from app.services.feedback_chat import CHAT_PENDING_LEASE_SECONDS, read_chat, read_chat_transcript, submit_message

router = APIRouter(tags=["feedback-chat"])


@router.get("/{session_id}/feedback-chat", response_model=FeedbackChatState)
def get_feedback_chat(session_id: UUID, request: Request, response: Response, user: UserContext = Depends(require_roles("candidate", "admin", "hiring_manager", "hiring_specialist"))):
    if user.role != "candidate":
        return read_chat_transcript(session_id=session_id, tenant_id=user.tenant_id)
    version = read_poll_version(session_id, user, "feedback-chat",
                                pending_reply_cutoff=datetime.now(timezone.utc) - timedelta(seconds=CHAT_PENDING_LEASE_SECONDS))
    if unchanged := poll_not_modified(request, version, session_id, user, "feedback-chat"):
        return unchanged
    body = read_chat(session_id=session_id, tenant_id=user.tenant_id, candidate_id=user.user_id)
    set_poll_etag(response, version, session_id, user, "feedback-chat")
    return body


@router.post("/{session_id}/feedback-chat/messages", response_model=FeedbackChatExchange, status_code=202)
def post_feedback_chat_message(session_id: UUID, payload: FeedbackChatRequest, user: UserContext = Depends(require_roles("candidate"))):
    return submit_message(session_id=session_id, tenant_id=user.tenant_id, candidate_id=user.user_id, text=payload.text)
