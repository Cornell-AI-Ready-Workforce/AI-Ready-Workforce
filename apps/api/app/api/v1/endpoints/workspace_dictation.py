"""Transcribe one dictation recording of a participant."""

from uuid import UUID

from anyio import CapacityLimiter, to_thread
from fastapi import Depends, File, Form, HTTPException, UploadFile, status

from app.api.deps import require_roles
from app.api.v1.endpoints.session_access import get_session_for_access
from app.api.workspace_access import _require_workspace_mutable
from app.core.security import UserContext
from app.schemas.workspace import CandidateWorkspaceDictationTranscription
from app.services.workspace_dictation import (
    MAX_DICTATION_BYTES,
    WorkspaceDictationError,
    effective_workspace_dictation_mode,
    transcribe_workspace_dictation,
)

# A hung transcription must not hold the threads that serve every other sync route.
_DICTATION_LIMITER = CapacityLimiter(16)


async def post_workspace_dictation(
    session_id: UUID,
    duration_ms: int = Form(...),
    file: UploadFile = File(...),
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateWorkspaceDictationTranscription:
    return await to_thread.run_sync(
        _transcribe_dictation, session_id, duration_ms, file, user, limiter=_DICTATION_LIMITER,
    )


def _transcribe_dictation(
    session_id: UUID, duration_ms: int, file: UploadFile, user: UserContext,
) -> CandidateWorkspaceDictationTranscription:
    session = get_session_for_access(session_id, user, allow_reviewer=False)
    _require_workspace_mutable(session, user)
    if effective_workspace_dictation_mode(session) == "off":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="workspace_dictation_unavailable",
        )
    try:
        audio_bytes = file.file.read(MAX_DICTATION_BYTES + 1)
    finally:
        file.file.close()
    try:
        policy = session.get("policy") if isinstance(session.get("policy"), dict) else {}
        result = transcribe_workspace_dictation(
            tenant_id=user.tenant_id,
            session_id=str(session_id),
            audio_bytes=audio_bytes,
            media_type=file.content_type or "application/octet-stream",
            duration_ms=duration_ms,
            raw_content_retained=bool(policy.get("raw_content_opt_in")),
        )
    except WorkspaceDictationError as exc:
        code = str(exc)
        status_code = (
            status.HTTP_502_BAD_GATEWAY
            if code == "workspace_dictation_transcription_failed"
            else (
                status.HTTP_409_CONFLICT
                if code == "workspace_dictation_recording_unavailable"
                else status.HTTP_400_BAD_REQUEST
            )
        )
        raise HTTPException(status_code=status_code, detail=code) from exc
    return CandidateWorkspaceDictationTranscription.model_validate(result)
