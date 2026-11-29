"""Sanitized workspace conflicts at the HTTP boundary."""
from fastapi import HTTPException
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

