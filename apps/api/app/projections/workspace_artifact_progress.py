"""Body-free artifact eligibility for Cowork Workspace progress."""

from collections.abc import Callable, Collection
from dataclasses import dataclass

from app.core.workspace_errors import WorkspaceConflictError
from app.db.router import get_session_for_tenant
from app.repositories.workspace_poll import read_workspace_artifact_lineage, workspace_seed_matches


def artifact_origin(artifact: dict, latest: dict | None, get_revision: Callable[[str], dict]) -> dict:
    if latest is None:
        raise WorkspaceConflictError("revision_not_found")
    revision = latest
    visited = {str(artifact["latest_revision_id"])}
    while revision.get("revision_number") != 1:
        parent = revision.get("parent_revision_id")
        if not isinstance(parent, str) or not parent or parent in visited:
            raise WorkspaceConflictError("artifact_lineage_broken")
        visited.add(parent)
        revision = get_revision(parent)
    if (
        str(revision.get("artifact_id")) != str(artifact["artifact_id"])
        or str(revision.get("session_id")) != str(artifact["session_id"])
    ):
        raise WorkspaceConflictError("artifact_lineage_broken")
    return revision


def deliverable_material(
    origin: dict, source_pack_id: str, material_ids: Collection[str],
) -> tuple[bool, str | None]:
    metadata = origin.get("metadata")
    if not isinstance(metadata, dict):
        raise WorkspaceConflictError("artifact_lineage_broken")
    pack = str(metadata.get("source_pack_id") or "")
    material = metadata.get("material_id")
    if pack == source_pack_id and material in material_ids:
        return True, material
    return not pack and material is None, None


@dataclass(frozen=True)
class WorkspaceArtifactMatch:
    artifact_id: str
    material_id: str | None


def workspace_artifact_progress(
    session_id: str,
    *,
    tenant_id: str,
    source_pack_id: str,
    material_ids: Collection[str],
    seed_content: Callable[[str], str | dict],
) -> tuple[list[WorkspaceArtifactMatch], dict[str, str]]:
    with get_session_for_tenant(tenant_id) as db:
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        artifacts, revisions = read_workspace_artifact_lineage(db, session_id, tenant_id=tenant_id)
        matches = []
        titles = {}
        seeds = {}
        for artifact in artifacts:
            artifact_id = artifact["artifact_id"]
            titles[artifact_id] = str(artifact.get("title") or "Deliverable")
            latest_id = artifact["latest_revision_id"]
            latest = revisions.get(latest_id)
            if latest_id and (latest is None or latest["artifact_id"] != artifact_id):
                raise WorkspaceConflictError("revision_not_found")
            if artifact["status"] not in {"active", "candidate_owned"}:
                continue
            origin = artifact_origin(artifact, latest, revisions.__getitem__)
            eligible, material_id = deliverable_material(origin, source_pack_id, material_ids)
            if eligible:
                matches.append(WorkspaceArtifactMatch(artifact_id, material_id))
                if material_id is not None:
                    seeds[origin["revision_id"]] = seed_content(material_id)
        if not workspace_seed_matches(db, session_id, tenant_id=tenant_id, seeds=seeds):
            raise WorkspaceConflictError("artifact_seed_mismatch")
        return matches, titles
