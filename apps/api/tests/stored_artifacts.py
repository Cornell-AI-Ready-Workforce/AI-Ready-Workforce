"""Historical workspace rows for reader tests; bypass the current write contract."""

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from app.content.candidate_workspace_identity import workspace_content_hash
from app.content.formats import resolve_format
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_formats import _normalized_workspace_content


def stored_artifact(
    *, session_id: str, artifact_type: str, title: str, content: Any,
    created_by_actor: str, metadata: dict[str, Any] | None = None, status: str = "active",
) -> dict[str, Any]:
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    artifact_id, revision_id = str(uuid4()), str(uuid4())
    now = datetime.now(timezone.utc).isoformat()
    artifact = {
        "artifact_id": artifact_id, "tenant_id": session.tenant_id, "session_id": session_id,
        "artifact_type": artifact_type, "title": title, "status": status,
        "latest_revision_id": revision_id, "created_by_actor": created_by_actor,
        "created_at": now, "updated_at": now,
    }
    normalized = _normalized_workspace_content(content)
    revision = {
        "revision_id": revision_id, "tenant_id": session.tenant_id, "session_id": session_id,
        "artifact_id": artifact_id, "parent_revision_id": None, "revision_number": 1,
        "content": normalized, "content_hash": workspace_content_hash(normalized),
        "metadata": deepcopy(metadata or {}), "created_by_actor": created_by_actor,
        "created_by_subject": None, "creation_reason": "import", "created_from_changeset_id": None,
        "client_save_id": None, "content_purged_at": None, "created_at": now,
    }
    revision["format"] = resolve_format(artifact, revision).format_id
    # Match seed_stored_artifact: historical envelopes enter the store directly.
    store.candidate_workspace_artifacts[artifact_id] = artifact
    store.candidate_workspace_artifact_revisions[revision_id] = revision
    return workspace_service.get_artifact(artifact_id)


def stored_revision(*, artifact_id: str, content: Any, created_by_actor: str) -> dict[str, Any]:
    artifact = store.candidate_workspace_artifacts[artifact_id]
    previous = store.candidate_workspace_artifact_revisions[artifact["latest_revision_id"]]
    revision_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()
    normalized = _normalized_workspace_content(content)
    revision = {**deepcopy(previous), "revision_id": revision_id,
                "parent_revision_id": previous["revision_id"], "revision_number": previous["revision_number"] + 1,
                "content": normalized, "content_hash": workspace_content_hash(normalized),
                "created_by_actor": created_by_actor, "created_by_subject": None, "creation_reason": "import",
                "created_from_changeset_id": None, "client_save_id": None, "content_purged_at": None,
                "created_at": now}
    revision["format"] = resolve_format(artifact, {**revision, "format": None}).format_id
    store.candidate_workspace_artifact_revisions[revision_id] = revision
    artifact.update(latest_revision_id=revision_id, updated_at=now)
    store.candidate_workspace_artifacts[artifact_id] = artifact
    return workspace_service.get_artifact(artifact_id)
