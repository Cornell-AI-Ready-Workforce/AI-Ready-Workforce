"""Sources a participant attaches to chat messages (L346, L531).

The Assistant reads only the sources attached to the participant's messages up to
and including the message it answers. The ids live in the message metadata under a
server-owned key; the API shows them as ``attached_artifact_ids``.
"""

from __future__ import annotations

from typing import Any

from app.core.workspace_errors import WorkspaceConflictError, WorkspaceError
from app.repositories.store import store
from app.schemas.workspace import CandidateWorkspaceMessageCreate
from app.services.candidate_workspace import workspace_service

ATTACHED_ARTIFACT_IDS = "attached_artifact_ids"


def _attached(message: dict[str, Any]) -> list[str]:
    metadata = message.get("metadata")
    ids = metadata.get(ATTACHED_ARTIFACT_IDS) if isinstance(metadata, dict) else None
    return [str(artifact_id) for artifact_id in ids] if isinstance(ids, list) else []


def _sources_of_session(session_id: str, ids: list[str]) -> bool:
    """True when each id is a source file of this session: the only files a participant can attach.

    Reads the artifact rows only; file content lives in revisions and is not loaded."""
    rows = store.candidate_workspace_artifacts.get_many(ids)
    return len(rows) == len(ids) and all(
        str(row["session_id"]) == str(session_id) and row.get("status") == "source" for row in rows
    )


def _attached_before(messages: list[dict[str, Any]], seq: int) -> set[str]:
    return {
        artifact_id
        for message in messages
        if message.get("role") == "candidate" and int(message["seq"]) < seq
        for artifact_id in _attached(message)
    }


def attached_source_ids(session_id: str, through_message_id: str) -> frozenset[str]:
    """Return the sources attached to the participant's messages up to and including this one."""
    messages = workspace_service.list_messages(session_id)
    through = next((m for m in messages if str(m["message_id"]) == str(through_message_id)), None)
    if through is None:
        raise WorkspaceConflictError("request_message_not_found")
    return frozenset(_attached_before(messages, int(through["seq"]) + 1))


def post_candidate_message(
    *,
    session_id: str,
    payload: CandidateWorkspaceMessageCreate,
    created_by_subject: str,
) -> dict[str, Any]:
    """Append a participant message with its attached sources.

    The store writes one workspace_source_attached event per source in the message's transaction."""
    ids = payload.attached_artifact_ids
    if ids and (len(set(ids)) != len(ids) or not _sources_of_session(session_id, ids)):
        raise WorkspaceError("workspace_attachment_not_source")
    return workspace_service.append_message(
        session_id=session_id,
        role="candidate",
        body=payload.body,
        created_by_actor="candidate",
        metadata={**payload.metadata, ATTACHED_ARTIFACT_IDS: ids} if ids else payload.metadata,
        created_by_subject=created_by_subject,
    )
