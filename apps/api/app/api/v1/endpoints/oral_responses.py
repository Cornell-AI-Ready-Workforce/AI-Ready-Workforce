from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from app.services.candidate_session_access import require_candidate_session_mutable
from app.api.deps import require_roles
from app.api.v1.endpoints.session_access import get_session_for_access
from app.core.security import UserContext
from app.core.request_context import get_request_id
from app.schemas.workspace import OralResponse, OralResponseListResponse
from app.repositories.audit import audit
from app.services import oral_responses as oral_response_service
from app.services.assessment_preflight import require_assessment_preflight_acknowledgement
from app.repositories.runtime import session_repository
from app.services.workspace_dictation import MAX_DICTATION_BYTES

router = APIRouter(prefix="/v1/sessions", tags=["oral-responses"])
logger = logging.getLogger("aiw.oral_responses")


@router.post("/{session_id}/oral-responses", response_model=OralResponse, status_code=status.HTTP_201_CREATED)
def upload_oral_response(
    session_id: UUID,
    clip_type: str = Form(...),
    duration_ms: int = Form(...),
    question_id: str | None = Form(default=None),
    file: UploadFile = File(...),
    user: UserContext = Depends(require_roles("candidate")),
) -> OralResponse:
    session_payload = get_session_for_access(session_id, user, allow_reviewer=False)
    require_candidate_session_mutable(session_payload)
    require_assessment_preflight_acknowledgement(session_id, session_payload)
    session = session_repository.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if not clip_type.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="clip_type is required")
    if duration_ms <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="duration_ms must be > 0")

    mime_type = file.content_type or "application/octet-stream"
    try:
        file_bytes = file.file.read(MAX_DICTATION_BYTES + 1)
    finally:
        file.file.close()
    if len(file_bytes) > MAX_DICTATION_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="oral_response_too_large")
    if not file_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Audio file cannot be empty")

    session_policy = session_payload.get("policy", {}) if isinstance(session_payload, dict) else {}
    raw_content_retained = bool(session_policy.get("raw_content_opt_in", False))
    normalized_question_id = question_id.strip() if isinstance(question_id, str) and question_id.strip() else None

    try:
        transcription = oral_response_service.transcribe_oral_response(
            file_bytes,
            mime_type,
            tenant_id=user.tenant_id,
            session_id=str(session_id),
            purpose="oral_response_transcription",
        )
    except Exception as error:
        request_id = get_request_id()
        logger.error(
            "oral_transcription_failed",
            extra={
                "request_id": request_id,
                "error_type": type(error).__name__,
            },
        )
        session_repository.append_events(
            session_id,
            [
                {
                    "event_type": "oral_response_transcription_failed",
                    "payload": {
                        "clip_type": clip_type.strip(),
                        "question_id": normalized_question_id,
                        "error_code": "oral_transcription_failed",
                        "request_id": request_id,
                    },
                }
            ], producer="oral_responses",
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "detail": "Oral response transcription failed",
                "error_code": "oral_transcription_failed",
            },
        ) from error

    oral_response = oral_response_service.create_oral_response(
        session_id=session_id,
        clip_type=clip_type.strip(),
        question_id=normalized_question_id,
        duration_ms=duration_ms,
        mime_type=mime_type,
        transcript_text=str(transcription["transcript_text"]) if raw_content_retained else "",
        transcription_model=str(transcription["transcription_model"]),
        request_id=str(transcription["request_id"]) if transcription["request_id"] else None,
        audio_retained=raw_content_retained,
        audio_bytes=file_bytes if raw_content_retained else None,
    )

    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "oral_response_uploaded",
                "payload": {
                    "oral_response_id": str(oral_response.id),
                    "clip_type": oral_response.clip_type,
                    "question_id": oral_response.question_id,
                    "duration_ms": oral_response.duration_ms,
                    "raw_content_retained": raw_content_retained,
                },
            },
            {
                "event_type": "oral_response_transcribed",
                "payload": {
                    "oral_response_id": str(oral_response.id),
                    "clip_type": oral_response.clip_type,
                    "question_id": oral_response.question_id,
                    "transcription_model": oral_response.transcription_model,
                    "request_id": oral_response.request_id,
                },
            },
        ], producer="oral_responses",
    )
    audit(
        user,
        "create_oral_response",
        "session",
        str(session_id),
        {
            "oral_response_id": str(oral_response.id),
            "clip_type": oral_response.clip_type,
            "question_id": oral_response.question_id,
            "raw_content_retained": raw_content_retained,
        },
    )
    return oral_response


@router.get("/{session_id}/oral-responses", response_model=OralResponseListResponse)
def get_oral_responses(
    session_id: UUID,
    user: UserContext = Depends(require_roles("candidate", "admin", "hiring_manager", "hiring_specialist")),
) -> OralResponseListResponse:
    get_session_for_access(session_id, user)
    return OralResponseListResponse(items=oral_response_service.list_oral_responses(session_id))
