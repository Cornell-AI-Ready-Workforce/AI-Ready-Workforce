"""Format detection and write canonicalization for the workspace service.

A body or content mode that the format registry refuses is a workspace
conflict with the registry's sanitized code (for example `format_unknown`).
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.content.formats import FormatError, canonical_write, resolve_format
from app.core.workspace_errors import WorkspaceConflictError
from app.schemas.documents import is_document_v1, validate_document_v1


def _normalized_workspace_content(content: Any) -> Any:
    if is_document_v1(content):
        return validate_document_v1(content)
    return deepcopy(content)


def workspace_format_id(artifact: dict[str, Any], revision: dict[str, Any]) -> str:
    try:
        return resolve_format(artifact, revision).format_id
    except FormatError as exc:
        raise WorkspaceConflictError(str(exc)) from exc


def writable_workspace_format(artifact: dict[str, Any], revision: dict[str, Any]) -> str:
    format_id = workspace_format_id(artifact, revision)
    if format_id == "document_v1":
        raise WorkspaceConflictError("format_retired")
    return format_id


def workspace_canonical_write(content: Any, metadata: dict[str, Any] | None, artifact: dict[str, Any]) -> tuple[Any, str]:
    try:
        return canonical_write(content, metadata, artifact)
    except FormatError as exc:
        raise WorkspaceConflictError(str(exc)) from exc
