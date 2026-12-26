"""Read the workspace artifacts that can fill a deliverable, each with its frozen source material."""

from dataclasses import dataclass
from typing import Any

from app.content.formats import resolve_format
from app.core.workspace_errors import WorkspaceConflictError
from app.db.router import get_session_for_tenant
from app.projections.workspace_artifact_progress import artifact_origin, deliverable_material
from app.repositories.workspace_poll import read_workspace_artifact_lineage
from app.schemas.source_packs import SourcePackMaterial
from app.services.candidate_workspace import workspace_service
from app.services.source_pack_workspace import workspace_content_for_material


@dataclass(frozen=True)
class WorkspaceDeliverableArtifact:
    artifact_id: str
    title: str
    revision_id: str
    content_hash: str
    content: Any
    material_id: str | None
    format: str


def read_deliverable_artifacts(
    session_id: str,
    *,
    tenant_id: str,
    source_pack_id: str,
    required_materials: dict[str, SourcePackMaterial],
) -> list[WorkspaceDeliverableArtifact]:
    listed = workspace_service.list_artifacts(session_id)
    # Read the lineage after the list, so that it holds every listed revision.
    with get_session_for_tenant(tenant_id) as db:
        _, revisions = read_workspace_artifact_lineage(db, session_id, tenant_id=tenant_id)
    artifacts: list[WorkspaceDeliverableArtifact] = []
    for artifact in listed:
        if artifact.get("status") not in {"active", "candidate_owned"}:
            continue
        latest_revision = artifact["latest_revision"]
        origin = artifact_origin(artifact, latest_revision, revisions.__getitem__)
        eligible, material_id = deliverable_material(origin, source_pack_id, required_materials)
        if not eligible:
            continue
        if material_id is not None:
            # The lineage read holds no file bodies.
            seed = origin if origin is latest_revision else workspace_service.get_revision(str(origin["revision_id"]))
            if seed.get("content") != workspace_content_for_material(required_materials[material_id]):
                raise WorkspaceConflictError("artifact_seed_mismatch")
        artifacts.append(
            WorkspaceDeliverableArtifact(
                artifact_id=str(artifact["artifact_id"]),
                title=str(artifact.get("title") or "Deliverable"),
                revision_id=str(artifact["latest_revision_id"]),
                content_hash=str(latest_revision.get("content_hash") or ""),
                content=latest_revision.get("content"),
                material_id=material_id,
                format=resolve_format(artifact, latest_revision).format_id,
            )
        )
    return artifacts
