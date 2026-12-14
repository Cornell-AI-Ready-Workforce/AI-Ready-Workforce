"""Sanitized workspace conflicts at the HTTP boundary."""
from fastapi import HTTPException, status
from app.services.candidate_workspace_turn.errors import CandidateWorkspaceAssistantTurnError
from app.core.workspace_errors import WorkspaceError

def _error_code(exc: WorkspaceError) -> str:
    return str(exc).split(":", 1)[0] or "workspace_error"



def _workspace_exception(exc: WorkspaceError) -> HTTPException:
    code = _error_code(exc)
    if code == "format_retired":
        return HTTPException(status_code=409, detail={"error_code": code,
            "detail": "document_v1 is read only. Ask the scenario owner to use convert_material and start a new session."})
    status_code = 404 if code in {"artifact_not_found", "changeset_not_found", "session_not_found"} else (
        422 if code == "workspace_attachment_not_source" else 409)
    return HTTPException(status_code=status_code, detail=str(exc))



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
