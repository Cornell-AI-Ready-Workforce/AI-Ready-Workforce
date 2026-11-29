from __future__ import annotations
from app.api.workspace_errors import _error_code, _workspace_exception

from time import monotonic
from typing import Literal
from uuid import UUID, uuid4

from anyio import CapacityLimiter
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status

from app.core.candidate_session import (
    CANDIDATE_MUTABLE_SESSION_STATUSES,
)
from app.api.deps import (
    require_roles,
)
from app.api.workspace_access import _require_workspace_mutable, _require_workspace_readable, refuse_retired_workspace
from app.api.polling import poll_etag, poll_not_modified
from app.api.workspace_payloads import artifact_payloads, revision_payloads, save_body, stale_revision_conflict
from app.api.workspace_progress_poll import progress_etag, progress_not_modified
from app.api.workspace_conversation_poll import active_turn_etag, conversation_poll_etag
from app.api.workspace_assistant_turn import _TURN_WAIT_SECONDS, TURN_RESPONSES, wait_turn
from app.api.v1.endpoints.session_access import get_session_for_access
from app.core.config import get_settings
from app.core.security import UserContext
from app.repositories.workspace_poll import list_workspace_artifacts as read_workspace_artifacts, workspace_poll_version
from app.schemas.workspace import (
    CandidateWorkspaceArtifactRevisionRestore,
    CandidateWorkspaceArtifactViewCreate,
    CandidateWorkspaceDeckRefusalResponse,
    CandidateWorkspaceStaleRevisionResponse,
)
from app.schemas.workspace_output import CandidateWorkspaceOutputRefusalResponse, CandidateWorkspaceOutputTransactionCreate
from app.schemas.common import (
    ErrorResponse,
)
from app.schemas.workspace import (
    CandidateWorkspaceAssistantTurnCancelRequest,
    CandidateWorkspaceAssistantTurnCancelResponse,
    CandidateWorkspaceAssistantTurnRequest,
    CandidateWorkspaceAssistantTurnResponse,
    CandidateWorkspaceArtifact,
    CandidateWorkspaceArtifactListResponse,
    CandidateWorkspaceArtifactRevisionCreate,
    CandidateWorkspaceDeckTransactionCreate,
    CandidateWorkspaceArtifactRevisionCreateResponse,
    CandidateWorkspaceArtifactRevisionListResponse,
    CandidateWorkspaceConversationResponse,
    CandidateWorkspaceContextItem,
    CandidateWorkspaceContextItemCreate,
    CandidateWorkspaceContextItemListResponse,
    CandidateWorkspaceDictationTranscription,
    CandidateWorkspaceDeliverableProgress,
    CandidateWorkspaceDeliverableSelectionRequest,
    CandidateWorkspaceMessage,
    CandidateWorkspaceMessageCreate,
    CandidateWorkspaceMessageListResponse,
    CandidateWorkspaceProgressResponse,
    CandidateWorkspaceProgressStep,
    CandidateRuntimeProfile,
)
from app.repositories.audit import audit
from app.core.workspace_errors import (
    WorkspaceConflictError,
    WorkspaceError,
    WorkspacePermissionError,
)
from app.services.candidate_workspace import (
    workspace_service,
)
from app.services.candidate_workspace_turn.errors import (
    CandidateWorkspaceAssistantTurnError,
)
from app.services.candidate_workspace_turn.lifecycle import (
    cancel_candidate_workspace_assistant_turn,
)
from app.services.candidate_workspace_assistant_turn import (
    run_candidate_workspace_assistant_turn,
)
from app.services.cowork_brief import (
    CoworkBriefError,
    CoworkSubmissionGateError,
    cowork_deliverable_progress,
    select_cowork_deliverable_artifact,
)
from app.services.cowork_session import is_cowork_workspace_session
from app.repositories.runtime import session_repository
from app.repositories.session_clock import (
    session_deadline,
    session_time_expired,
)
from app.services.session_timebox import (
    session_timebox_state,
)
from app.services.session_runtime_profiles import RuntimeProfileError, load_runtime_profile, runtime_profile_summary
from app.services.workspace_source_attachments import post_candidate_message
from app.services.workspace_dictation import (
    MAX_DICTATION_BYTES,
    WorkspaceDictationError,
    effective_workspace_dictation_mode,
    transcribe_workspace_dictation,
)

router = APIRouter(prefix="/v1/sessions", tags=["candidate-workspace"])

_ASSISTANT_TURN_LIMITER = CapacityLimiter(get_settings().assistant_turn_thread_limit)


def _set_poll_etag(response: Response, etag: str, version: str, session_id: UUID, user: UserContext) -> None:
    # Services read in several transactions. Never attach a reusable validator
    # to a body assembled across a concurrent write (including lazy freeze).
    # A unique validator is strong but deliberately cannot match the next poll.
    if workspace_poll_version(str(session_id), tenant_id=user.tenant_id) != version:
        etag = f'"{uuid4()}"'
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "private, no-cache"






def _assistant_turn_exception(exc: CandidateWorkspaceAssistantTurnError) -> HTTPException:
    code = str(exc).split(":", 1)[0] or "assistant_turn_failed"
    if code == "request_message_not_found":
        status_code = status.HTTP_404_NOT_FOUND
    elif code == "assistant_turn_provider_unavailable":
        status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    else:
        status_code = status.HTTP_409_CONFLICT
    return HTTPException(
        status_code=status_code,
        detail={"detail": code, "error_code": code},
    )


@router.get("/{session_id}/workspace/runtime-profile", response_model=CandidateRuntimeProfile)
def get_runtime_profile(
    session_id: UUID,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateRuntimeProfile:
    session = get_session_for_access(session_id, user, allow_reviewer=False)
    _require_workspace_readable(session, user)
    try:
        summary = runtime_profile_summary(load_runtime_profile())
    except RuntimeProfileError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return CandidateRuntimeProfile.model_validate(summary)


@router.get("/{session_id}/workspace/artifacts", response_model=CandidateWorkspaceArtifactListResponse)
def list_workspace_artifacts(
    session_id: UUID,
    request: Request,
    response: Response,
    user: UserContext = Depends(require_roles("candidate", "admin", "hiring_manager", "hiring_specialist")),
) -> CandidateWorkspaceArtifactListResponse:
    version = workspace_poll_version(str(session_id), tenant_id=user.tenant_id)
    etag = poll_etag(version, session_id, user, "artifacts")
    unchanged = poll_not_modified(request, etag)
    session = get_session_for_access(session_id, user, access_only=unchanged is not None)
    _require_workspace_readable(session, user)
    if unchanged is not None:
        return unchanged
    body = CandidateWorkspaceArtifactListResponse(items=artifact_payloads(
        read_workspace_artifacts(str(session_id), tenant_id=user.tenant_id), session, staff=user.role != "candidate"))
    _set_poll_etag(response, etag, version, session_id, user)
    return body


@router.get("/{session_id}/workspace/artifacts/{artifact_id}", response_model=CandidateWorkspaceArtifact)
def get_workspace_artifact(
    session_id: UUID,
    artifact_id: UUID,
    open_trigger: Literal["candidate", "assistant_update"] = "candidate",
    user: UserContext = Depends(require_roles("candidate", "admin", "hiring_manager", "hiring_specialist")),
) -> CandidateWorkspaceArtifact:
    session = get_session_for_access(session_id, user)
    candidate_active = (
        user.role == "candidate"
        and str(session.get("status") or "").strip().lower() in CANDIDATE_MUTABLE_SESSION_STATUSES
    )
    events = session_repository.list_events(session_id) if candidate_active else None
    _require_workspace_readable(session, user, events=events)
    try:
        artifact = workspace_service.get_artifact(str(artifact_id))
    except WorkspaceError as exc:
        raise _workspace_exception(exc) from exc
    if artifact["session_id"] != str(session_id):
        raise HTTPException(status_code=404, detail="Artifact not found")
    if (
        candidate_active
        # WS19 P-2: past the deadline no new scoreable evidence accrues, even
        # in the poll window before the lazy freeze lands.
        and not session_time_expired(session, events=events)
    ):
        latest_revision = artifact.get("latest_revision") if isinstance(artifact.get("latest_revision"), dict) else {}
        metadata = latest_revision.get("metadata") if isinstance(latest_revision.get("metadata"), dict) else {}
        session_repository.append_events(
            session_id,
            [
                {
                    "event_type": "workspace_artifact_opened",
                    "payload": {
                        "trigger": open_trigger,
                        "artifact_id": artifact["artifact_id"],
                        "artifact_type": artifact["artifact_type"],
                        "title": artifact["title"],
                        "path": metadata.get("path") or artifact["title"],
                        "status": artifact["status"],
                        "content_hash": latest_revision.get("content_hash"),
                        "revision_id": latest_revision.get("revision_id"),
                        "revision_number": latest_revision.get("revision_number"),
                        "source_pack_id": metadata.get("source_pack_id"),
                        "material_id": metadata.get("material_id"),
                    },
                }
            ], producer="candidate_workspace",
        )
    return CandidateWorkspaceArtifact.model_validate(
        artifact_payloads([artifact], session, staff=user.role != "candidate")[0]
    )


@router.post("/{session_id}/workspace/artifacts/{artifact_id}/views", status_code=status.HTTP_204_NO_CONTENT)
def view_workspace_artifact(
    session_id: UUID,
    artifact_id: UUID,
    payload: CandidateWorkspaceArtifactViewCreate,
    user: UserContext = Depends(require_roles("candidate")),
) -> None:
    session = get_session_for_access(session_id, user)
    try:
        artifact = workspace_service.get_artifact(str(artifact_id))
        if artifact["session_id"] != str(session_id):
            raise WorkspaceConflictError("artifact_not_found")
        revision = workspace_service.get_revision(str(payload.revision_id))
    except WorkspaceError as exc:
        if _error_code(exc) == "revision_not_found":
            raise HTTPException(status_code=404, detail="Revision not found") from exc
        raise _workspace_exception(exc) from exc
    if revision["artifact_id"] != str(artifact_id) or revision["session_id"] != str(session_id):
        raise HTTPException(status_code=404, detail="Revision not found")
    refuse_retired_workspace(session)  # Item 41 (D1): any status, before preflight and clock.
    _require_workspace_readable(session, user)
    if (str(session.get("status") or "").strip().lower() in CANDIDATE_MUTABLE_SESSION_STATUSES
            and not session_time_expired(session)):
        session_repository.append_events(session_id, [{
            "event_type": "workspace_artifact_viewed",
            "payload": {
                "artifact_id": artifact["artifact_id"],
                "revision_id": revision["revision_id"],
                "revision_number": revision["revision_number"],
                "view_mode": payload.view_mode,
                "content_hash": revision["content_hash"],
            },
        }], producer="candidate_workspace")


@router.get(
    "/{session_id}/workspace/artifacts/{artifact_id}/revisions",
    response_model=CandidateWorkspaceArtifactRevisionListResponse,
)
def list_workspace_artifact_revisions(
    session_id: UUID,
    artifact_id: UUID,
    user: UserContext = Depends(
        require_roles("candidate", "admin", "hiring_manager", "hiring_specialist")
    ),
) -> CandidateWorkspaceArtifactRevisionListResponse:
    session = get_session_for_access(session_id, user)
    _require_workspace_readable(session, user)
    try:
        revisions = workspace_service.list_revisions(str(artifact_id), session_id=str(session_id))
        artifact = workspace_service.get_artifact(str(artifact_id))
    except WorkspaceError as exc:
        raise _workspace_exception(exc) from exc
    return CandidateWorkspaceArtifactRevisionListResponse(
        items=revision_payloads(revisions, artifact, session, staff=user.role != "candidate"),
    )


@router.post(
    "/{session_id}/workspace/artifacts/{artifact_id}/revisions",
    response_model=CandidateWorkspaceArtifactRevisionCreateResponse,
    responses={409: {"model": CandidateWorkspaceDeckRefusalResponse | CandidateWorkspaceOutputRefusalResponse
                     | CandidateWorkspaceStaleRevisionResponse | ErrorResponse}},
    status_code=status.HTTP_201_CREATED,
)
def save_workspace_artifact_revision(
    session_id: UUID,
    artifact_id: UUID,
    payload: (CandidateWorkspaceArtifactRevisionCreate | CandidateWorkspaceDeckTransactionCreate
              | CandidateWorkspaceOutputTransactionCreate),
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateWorkspaceArtifactRevisionCreateResponse:
    session = get_session_for_access(session_id, user, allow_reviewer=False)
    _require_workspace_mutable(session, user)
    body = save_body(payload)
    base_content_hash = body["base_content_hash"]
    client_save_id = str(payload.client_save_id or uuid4())
    try:
        result = workspace_service.save_candidate_revision(
            tenant_id=user.tenant_id,
            session_id=str(session_id),
            candidate_id=user.user_id,
            artifact_id=str(artifact_id),
            base_revision_id=str(payload.base_revision_id),
            client_save_id=client_save_id,
            **body,
        )
    except WorkspaceConflictError as exc:
        if _error_code(exc) == "stale_base_revision" and exc.current_revision:
            workspace_service.record_candidate_save_conflict(
                tenant_id=user.tenant_id,
                session_id=str(session_id),
                candidate_id=user.user_id,
                artifact_id=str(artifact_id),
                base_revision_id=str(payload.base_revision_id),
                base_content_hash=base_content_hash,
                client_save_id=client_save_id,
            )
            raise stale_revision_conflict(exc.current_revision, str(artifact_id), session) from exc
        if exc.deck_error is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                "detail": str(exc), "error_code": _error_code(exc), **exc.deck_error,
            }) from exc
        raise _workspace_exception(exc) from exc
    except WorkspacePermissionError as exc:
        raise _workspace_exception(exc) from exc
    return CandidateWorkspaceArtifactRevisionCreateResponse(artifact=artifact_payloads([result["artifact"]], session)[0])


@router.post(
    "/{session_id}/workspace/artifacts/{artifact_id}/revisions/{revision_id}/restore",
    response_model=CandidateWorkspaceArtifactRevisionCreateResponse,
    responses={409: {"model": CandidateWorkspaceStaleRevisionResponse | ErrorResponse}},
    status_code=status.HTTP_201_CREATED,
)
def restore_workspace_artifact_revision(
    session_id: UUID,
    artifact_id: UUID,
    revision_id: UUID,
    payload: CandidateWorkspaceArtifactRevisionRestore,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateWorkspaceArtifactRevisionCreateResponse:
    session = get_session_for_access(session_id, user, allow_reviewer=False)
    _require_workspace_mutable(session, user)
    try:
        result = workspace_service.restore_candidate_revision(
            tenant_id=user.tenant_id, session_id=str(session_id), candidate_id=user.user_id,
            artifact_id=str(artifact_id), revision_id=str(revision_id),
            base_revision_id=str(payload.base_revision_id),
            base_content_hash=payload.base_content_hash, client_save_id=str(payload.client_save_id),
        )
    except WorkspaceConflictError as exc:
        if _error_code(exc) == "revision_not_found":
            raise HTTPException(status_code=404, detail="revision_not_found") from exc
        if _error_code(exc) == "stale_base_revision" and exc.current_revision:
            raise stale_revision_conflict(exc.current_revision, str(artifact_id), session) from exc
        raise _workspace_exception(exc) from exc
    return CandidateWorkspaceArtifactRevisionCreateResponse(artifact=artifact_payloads([result["artifact"]], session)[0])


@router.post(
    "/{session_id}/workspace/context",
    response_model=CandidateWorkspaceContextItem,
    status_code=201,
)
def post_workspace_context(
    session_id: UUID,
    payload: CandidateWorkspaceContextItemCreate,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateWorkspaceContextItem:
    session = get_session_for_access(session_id, user, allow_reviewer=False)
    _require_workspace_mutable(session, user)
    try:
        item = workspace_service.create_context_item(
            tenant_id=user.tenant_id,
            session_id=str(session_id),
            candidate_id=user.user_id,
            context_item_id=str(payload.context_item_id),
            source_kind=payload.source_kind,
            source_id=payload.source_id,
            source_revision_id=(
                str(payload.source_revision_id)
                if payload.source_revision_id is not None
                else None
            ),
            source_content_hash=payload.source_content_hash,
            segments=[segment.model_dump() for segment in payload.segments],
        )
    except WorkspaceError as exc:
        raise _workspace_exception(exc) from exc
    return CandidateWorkspaceContextItem.model_validate(item)


@router.get(
    "/{session_id}/workspace/context",
    response_model=CandidateWorkspaceContextItemListResponse,
)
def list_workspace_context(
    session_id: UUID,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateWorkspaceContextItemListResponse:
    session = get_session_for_access(session_id, user, allow_reviewer=False)
    _require_workspace_readable(session, user)
    try:
        items = workspace_service.list_pending_context_items(
            tenant_id=user.tenant_id,
            session_id=str(session_id),
            candidate_id=user.user_id,
        )
    except WorkspaceError as exc:
        raise _workspace_exception(exc) from exc
    return CandidateWorkspaceContextItemListResponse(
        items=[CandidateWorkspaceContextItem.model_validate(item) for item in items]
    )


@router.delete(
    "/{session_id}/workspace/context/{context_item_id}",
    response_model=CandidateWorkspaceContextItem,
)
def delete_workspace_context(
    session_id: UUID,
    context_item_id: UUID,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateWorkspaceContextItem:
    session = get_session_for_access(session_id, user, allow_reviewer=False)
    _require_workspace_mutable(session, user)
    try:
        item = workspace_service.remove_context_item(
            tenant_id=user.tenant_id,
            session_id=str(session_id),
            candidate_id=user.user_id,
            context_item_id=str(context_item_id),
        )
    except WorkspaceError as exc:
        raise _workspace_exception(exc) from exc
    return CandidateWorkspaceContextItem.model_validate(item)


@router.post(
    "/{session_id}/workspace/dictation/transcribe",
    response_model=CandidateWorkspaceDictationTranscription,
    status_code=201,
)
def post_workspace_dictation(
    session_id: UUID,
    duration_ms: int = Form(...),
    file: UploadFile = File(...),
    user: UserContext = Depends(require_roles("candidate")),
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


@router.post(
    "/{session_id}/workspace/messages",
    response_model=CandidateWorkspaceMessage,
    status_code=201,
)
def post_workspace_message(
    session_id: UUID,
    payload: CandidateWorkspaceMessageCreate,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateWorkspaceMessage:
    session = get_session_for_access(session_id, user, allow_reviewer=False)
    _require_workspace_mutable(session, user)
    try:
        message = post_candidate_message(session_id=str(session_id), payload=payload, created_by_subject=user.user_id)
    except WorkspaceError as exc:
        raise _workspace_exception(exc) from exc
    return CandidateWorkspaceMessage.model_validate(message)


@router.get("/{session_id}/workspace/messages", response_model=CandidateWorkspaceMessageListResponse)
def list_workspace_messages(
    session_id: UUID,
    user: UserContext = Depends(require_roles("candidate", "admin", "hiring_manager", "hiring_specialist")),
) -> CandidateWorkspaceMessageListResponse:
    session = get_session_for_access(session_id, user)
    _require_workspace_readable(session, user)
    return CandidateWorkspaceMessageListResponse(
        items=[
            CandidateWorkspaceMessage.model_validate(message)
            for message in workspace_service.list_messages(str(session_id))
        ]
    )


@router.get(
    "/{session_id}/workspace/conversation",
    response_model=CandidateWorkspaceConversationResponse,
)
def get_workspace_conversation(
    session_id: UUID,
    request: Request,
    response: Response,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateWorkspaceConversationResponse:
    version = workspace_poll_version(str(session_id), tenant_id=user.tenant_id)
    etag = conversation_poll_etag(request, version, session_id, user)
    unchanged = poll_not_modified(request, etag)
    session = get_session_for_access(session_id, user, allow_reviewer=False, access_only=unchanged is not None)
    _require_workspace_readable(session, user)
    if unchanged is not None:
        return unchanged
    try:
        conversation = workspace_service.conversation_items(
            str(session_id),
            tenant_id=user.tenant_id,
            session=session,
        )
    except WorkspaceError as exc:
        raise _workspace_exception(exc) from exc
    body = CandidateWorkspaceConversationResponse.model_validate(conversation)
    if body.active_turn is not None:
        etag = active_turn_etag(version, session_id, user, body.active_turn.started_at, conversation["live_progress"])
    _set_poll_etag(response, etag, version, session_id, user)
    return body


@router.post(
    "/{session_id}/workspace/assistant/turn",
    response_model=CandidateWorkspaceAssistantTurnResponse,
    status_code=201,
    responses=TURN_RESPONSES,
)
async def post_workspace_assistant_turn(
    session_id: UUID,
    payload: CandidateWorkspaceAssistantTurnRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateWorkspaceAssistantTurnResponse | Response:
    return await wait_turn(
        _post_workspace_assistant_turn, (session_id, payload, user, monotonic()),
        _ASSISTANT_TURN_LIMITER, _TURN_WAIT_SECONDS,
    )


def _post_workspace_assistant_turn(
    session_id: UUID,
    payload: CandidateWorkspaceAssistantTurnRequest,
    user: UserContext,
    request_received_at: float,
) -> CandidateWorkspaceAssistantTurnResponse:
    session = get_session_for_access(session_id, user, allow_reviewer=False)
    _require_workspace_mutable(session, user)
    policy = session.get("policy") if isinstance(session.get("policy"), dict) else {}
    if not is_cowork_workspace_session(policy):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="candidate workspace runtime required",
        )
    try:
        return run_candidate_workspace_assistant_turn(
            session_id=session_id,
            user=user,
            request_message_id=payload.request_message_id,
            retry_of_assistant_turn_id=payload.retry_of_assistant_turn_id,
            request_received_at=request_received_at,
        )
    except CandidateWorkspaceAssistantTurnError as exc:
        raise _assistant_turn_exception(exc) from exc


@router.post(
    "/{session_id}/workspace/assistant/turn/cancel",
    response_model=CandidateWorkspaceAssistantTurnCancelResponse,
)
def cancel_workspace_assistant_turn(
    session_id: UUID,
    payload: CandidateWorkspaceAssistantTurnCancelRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateWorkspaceAssistantTurnCancelResponse:
    session = get_session_for_access(session_id, user, allow_reviewer=False)
    _require_workspace_mutable(session, user)
    policy = session.get("policy") if isinstance(session.get("policy"), dict) else {}
    if not is_cowork_workspace_session(policy):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="candidate workspace runtime required",
        )
    try:
        outcome = cancel_candidate_workspace_assistant_turn(
            session_id=session_id,
            user=user,
            request_message_id=payload.request_message_id,
            retry_of_assistant_turn_id=payload.retry_of_assistant_turn_id,
        )
    except CandidateWorkspaceAssistantTurnError as exc:
        raise _assistant_turn_exception(exc) from exc
    return CandidateWorkspaceAssistantTurnCancelResponse.model_validate(outcome)


@router.get("/{session_id}/workspace/thread-history")
def get_workspace_thread_history(
    session_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> dict[str, list[dict]]:
    get_session_for_access(session_id, user)
    from app.projections import load_stream_slice, reviewer_thread

    stream = load_stream_slice(session_id, tenant_id=user.tenant_id)
    return {"messages": reviewer_thread(stream)}


@router.get("/{session_id}/workspace/progress", response_model=CandidateWorkspaceProgressResponse)
def get_workspace_progress(
    session_id: UUID,
    request: Request,
    response: Response,
    user: UserContext = Depends(require_roles("candidate", "admin", "hiring_manager", "hiring_specialist")),
) -> CandidateWorkspaceProgressResponse:
    version = workspace_poll_version(str(session_id), tenant_id=user.tenant_id)
    unchanged = progress_not_modified(request, version, session_id, user)
    session = get_session_for_access(session_id, user, access_only=unchanged is not None)
    _require_workspace_readable(session, user)
    if unchanged is not None:
        return unchanged
    from app.projections import load_stream_slice, session_progress
    from app.schemas.sessions import Session

    stream = load_stream_slice(session_id, tenant_id=user.tenant_id, progress=True)
    events = stream.events
    timebox_state = session_timebox_state(session, events=events)
    if user.role == "candidate" and (
        timebox_state == "expired" or session["status"] == "submitted"
    ):
        from app.services.session_timebox import freeze_expired_session_if_due

        freeze_expired_session_if_due(str(session_id), tenant_id=user.tenant_id)
        new_version = workspace_poll_version(str(session_id), tenant_id=user.tenant_id)
        # Expired submissions have a separate marker read in the finalizer.
        # Reload this snapshot only if the version changed during finalization.
        if new_version != version:
            session = get_session_for_access(session_id, user)
            stream = load_stream_slice(session_id, tenant_id=user.tenant_id, progress=True)
            events = stream.events
            version = new_version
        timebox_state = session_timebox_state(session, events=events)
    try:
        time_remaining_minutes = workspace_service.session_time_remaining_minutes(
            str(session_id), session=session, events=events,
        )
        deadline = session_deadline(session, events=events)
        etag = progress_etag(
            version, session_id, user, session=session, events=events,
            remaining=time_remaining_minutes, deadline=deadline, state=timebox_state,
        )
        if unchanged := poll_not_modified(request, etag):
            return unchanged
        steps = session_progress(
            stream,
            session=Session.model_validate(session),
            flow_config=dict(session["_instrument_snapshot"]["flow_config"]),
        )
    except WorkspaceError as exc:
        raise _workspace_exception(exc) from exc
    policy = session.get("policy") if isinstance(session.get("policy"), dict) else {}
    deliverables: list[dict] = []
    if is_cowork_workspace_session(policy):
        try:
            deliverables = cowork_deliverable_progress(
                session["_instrument_snapshot"],
                session_id=str(session_id),
                tenant_id=user.tenant_id,
                events=events,
                progress_poll=True,
            )
        except (CoworkBriefError, CoworkSubmissionGateError) as exc:
            detail = exc.code if isinstance(exc, CoworkSubmissionGateError) else str(exc)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=detail,
            ) from exc
    body = CandidateWorkspaceProgressResponse(
        steps=[CandidateWorkspaceProgressStep.model_validate(step) for step in steps],
        deliverables=[
            CandidateWorkspaceDeliverableProgress.model_validate(deliverable)
            for deliverable in deliverables
        ],
        time_remaining_minutes=time_remaining_minutes,
        timebox_deadline_at=deadline,
        timebox_state=timebox_state,
    )
    _set_poll_etag(response, etag, version, session_id, user)
    return body


@router.put(
    "/{session_id}/workspace/deliverables/{deliverable_key}/selection",
    response_model=CandidateWorkspaceDeliverableProgress,
)
def set_workspace_deliverable_selection(
    session_id: UUID,
    deliverable_key: str,
    payload: CandidateWorkspaceDeliverableSelectionRequest,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateWorkspaceDeliverableProgress:
    session = get_session_for_access(session_id, user, allow_reviewer=False)
    _require_workspace_mutable(session, user)
    policy = session.get("policy") if isinstance(session.get("policy"), dict) else {}
    if not is_cowork_workspace_session(policy):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="candidate workspace runtime required",
        )
    try:
        selection = select_cowork_deliverable_artifact(
            session["_instrument_snapshot"],
            session_id=str(session_id),
            tenant_id=user.tenant_id,
            deliverable_key=deliverable_key,
            artifact_id=str(payload.artifact_id) if payload.artifact_id else None,
        )
    except WorkspaceError as exc:
        raise _workspace_exception(exc) from exc
    except CoworkSubmissionGateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=exc.code,
        ) from exc
    audit(
        user,
        "select_deliverable",
        "session",
        str(session_id),
        {
            "deliverable_key": deliverable_key,
            "artifact_id": str(payload.artifact_id) if payload.artifact_id else None,
        },
    )
    return CandidateWorkspaceDeliverableProgress.model_validate(selection)
