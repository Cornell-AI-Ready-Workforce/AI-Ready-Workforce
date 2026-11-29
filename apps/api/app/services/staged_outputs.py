"""Staged shell files the Assistant promotes into the workspace: the visibility and integrity
check, and the decoded bytes."""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
from typing import Any

from app.core.workspace_errors import WorkspaceConflictError
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_change_errors import CandidateWorkspaceChangeCompilerError


def visible_staged_output(
    session_id: str,
    *,
    staged_output_id: Any,
    path: str,
) -> dict[str, Any]:
    if not isinstance(staged_output_id, str) or not staged_output_id.strip():
        raise CandidateWorkspaceChangeCompilerError("staged_output_id_invalid")
    try:
        staged = workspace_service.get_staged_output(staged_output_id)
    except WorkspaceConflictError as exc:
        raise CandidateWorkspaceChangeCompilerError(
            "staged_output_not_visible"
        ) from exc
    if (
        staged.get("session_id") != session_id
        or staged.get("created_by_actor") != "assistant"
        or staged.get("output_type") != "assistant_shell_file"
    ):
        raise CandidateWorkspaceChangeCompilerError("staged_output_not_visible")
    if staged.get("status") != "staged":
        raise CandidateWorkspaceChangeCompilerError("staged_output_not_staged")

    metadata = staged.get("metadata")
    if not isinstance(metadata, dict):
        raise CandidateWorkspaceChangeCompilerError("staged_output_metadata_invalid")
    metadata_path = metadata.get("path")
    digest = metadata.get("sha256")
    size_bytes = metadata.get("size_bytes")
    if (
        metadata_path != path
        or metadata.get("source_tool") != "shell"
        or not isinstance(digest, str)
        or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        or isinstance(size_bytes, bool)
        or not isinstance(size_bytes, int)
        or size_bytes < 0
    ):
        raise CandidateWorkspaceChangeCompilerError("staged_output_metadata_invalid")

    content = staged.get("content")
    if (
        not isinstance(content, dict)
        or set(content) != {"encoding", "data"}
        or content.get("encoding") != "base64"
        or not isinstance(content.get("data"), str)
    ):
        raise CandidateWorkspaceChangeCompilerError("staged_output_integrity_invalid")
    try:
        decoded = base64.b64decode(content["data"], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CandidateWorkspaceChangeCompilerError(
            "staged_output_integrity_invalid"
        ) from exc
    if len(decoded) != size_bytes or hashlib.sha256(decoded).hexdigest() != digest:
        raise CandidateWorkspaceChangeCompilerError("staged_output_integrity_invalid")
    return staged


def staged_output_bytes(staged: dict[str, Any]) -> bytes:
    """The file bytes of a staged output that passed `visible_staged_output`."""
    return base64.b64decode(staged["content"]["data"], validate=True)
