"""Workspace artifact and revision payloads with server-resolved format fields.

architecture/workspace-formats.md § API. `format_editable` and `read_only`
use the repository Save predicates, so they agree with a Save attempt; the
Save guards stay authoritative.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, status

from app.content.formats import resolve_format
from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
from app.repositories.sql_store_domains.workspace_content import (
    CANDIDATE_EDITABLE_ARTIFACT_STATUSES, candidate_direct_edit, candidate_save_shapes,
)
from app.schemas.workspace import CandidateWorkspaceArtifactRevisionCreate, CandidateWorkspaceDeckTransactionCreate
from app.schemas.workspace_output import CandidateWorkspaceOutputTransactionCreate
from app.services.candidate_workspace import workspace_service


def _session_open(session: dict[str, Any]) -> bool:
    """Save's session checks that need no query: a mutable status and direct edit.

    The time box and a closed run are left out to keep the poll query budget; their
    sweeps freeze the session, which then reads as read-only.
    """
    return (str(session.get("status") or "").strip().lower() in CANDIDATE_MUTABLE_SESSION_STATUSES
            and candidate_direct_edit(session.get("policy")))


def _revision_payload(revision: dict[str, Any], artifact: dict[str, Any], session_open: bool, staff: bool) -> dict[str, Any]:
    shapes = candidate_save_shapes(SimpleNamespace(title=artifact.get("title")), SimpleNamespace(
        content=revision.get("content"), metadata_json=revision.get("metadata")))
    editable = (session_open and bool(shapes) and artifact.get("status") in CANDIDATE_EDITABLE_ARTIFACT_STATUSES
                and revision.get("revision_id") == artifact.get("latest_revision_id")
                and revision.get("content") is not None and revision.get("content_purged_at") is None)
    spec = resolve_format(artifact, revision)
    payload = {**revision, "format": spec.format_id,
               "profile": spec.profile(revision.get("content"), revision.get("metadata")),
               "format_editable": bool(shapes), "read_only": not editable}
    if staff:
        payload["created_by_subject"] = None
    return payload


def revision_payloads(revisions: list[dict[str, Any]], artifact: dict[str, Any], session: dict[str, Any], *,
                      staff: bool = False) -> list[dict[str, Any]]:
    """Revisions as the API returns them; staff never see the candidate subject."""
    session_open = _session_open(session)
    return [_revision_payload(revision, artifact, session_open, staff) for revision in revisions]


def artifact_payloads(artifacts: list[dict[str, Any]], session: dict[str, Any], *,
                      staff: bool = False) -> list[dict[str, Any]]:
    """Artifacts with their latest revision; the artifact fields are the latest revision's."""
    session_open = _session_open(session)
    payloads = []
    for artifact in artifacts:
        latest = artifact.get("latest_revision")
        if isinstance(latest, dict):
            latest = _revision_payload(latest, artifact, session_open, staff)
        fields = latest if isinstance(latest, dict) else _revision_payload({}, artifact, session_open, staff)
        payloads.append({**artifact, "latest_revision": latest,
                         **{key: fields[key] for key in ("format", "profile", "format_editable", "read_only")}})
    return payloads


def stale_revision_conflict(current_revision: dict[str, Any], artifact_id: str, session: dict[str, Any]) -> HTTPException:
    artifact = workspace_service.get_artifact(artifact_id)
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
        "detail": "stale_base_revision", "error_code": "stale_base_revision",
        "current_revision": revision_payloads([current_revision], artifact, session)[0],
    })


def save_body(payload: CandidateWorkspaceArtifactRevisionCreate | CandidateWorkspaceDeckTransactionCreate
              | CandidateWorkspaceOutputTransactionCreate) -> dict[str, Any]:
    """The Save service arguments of one request body; transactions carry no content hash."""
    if isinstance(payload, CandidateWorkspaceArtifactRevisionCreate):
        return {"base_content_hash": payload.base_content_hash, "content": payload.content}
    key = "deck_ops" if isinstance(payload, CandidateWorkspaceDeckTransactionCreate) else "output_ops"
    return {"base_content_hash": None, "content": None, key: [op.model_dump(exclude_unset=True) for op in payload.ops]}
