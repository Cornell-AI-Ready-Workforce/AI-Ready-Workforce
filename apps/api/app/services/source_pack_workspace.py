from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.schemas.source_packs import SourcePack, SourcePackMaterial
from app.schemas.task_families import TaskFamily
from app.db.router import get_session_for_current_tenant
from app.projections.workspace_artifact_progress import artifact_origin
from app.repositories.workspace_poll import read_workspace_artifact_lineage
from app.core.workspace_errors import WorkspaceConflictError
from app.services.candidate_workspace import workspace_service
from app.content.material_retirement import refuse_retired_material
from app.content.document_compilation import compile_document_v1
from app.schemas.documents import CandidateWorkspaceDocumentError, validate_document_v1
from app.services.instrument_snapshot import (
    InstrumentSnapshotError,
    require_instrument_snapshot,
)
from app.repositories.runtime import (
    case_repository,
    session_repository,
    source_pack_repository,
)
from app.services.source_packs import is_generated_origin


class CandidateWorkspacePackError(ValueError):
    pass

class SourcePackWorkspaceSeedError(ValueError):
    pass


WORKSPACE_DELIVERABLE_SELECTION_EVENT = "workspace_deliverable_selection_changed"


@dataclass(frozen=True)
class SourcePackWorkspaceSeedPlan:
    pack: SourcePack
    materials: tuple[SourcePackMaterial, ...]


def candidate_visible_pack_materials(pack: SourcePack) -> list[SourcePackMaterial]:
    """Return candidate-facing pack content only.

    A material without an explicit boolean ``candidate_visible`` flag is an
    error, never a silent default (AGENTS.md § Build invariants).
    """
    visible: list[SourcePackMaterial] = []
    for material in pack.materials:
        flag = material.metadata.get("candidate_visible")
        if not isinstance(flag, bool):
            raise CandidateWorkspacePackError(f"material_missing_candidate_visible_flag:{material.id}")
        if flag:
            visible.append(material)
    return visible


def _candidate_visible_materials(pack: SourcePack) -> tuple[SourcePackMaterial, ...]:
    visible: list[SourcePackMaterial] = []
    for material in pack.materials:
        flag = material.metadata.get("candidate_visible")
        if not isinstance(flag, bool):
            raise SourcePackWorkspaceSeedError(
                f"source_pack_material_missing_candidate_visible_flag:{material.id}"
            )
        if flag:
            visible.append(material)
    if not visible:
        raise SourcePackWorkspaceSeedError(
            "candidate-visible source-pack material required for generated task family"
        )
    _require_candidate_deliverable_drafts(visible)
    return tuple(visible)


def _require_candidate_deliverable_drafts(
    materials: list[SourcePackMaterial] | tuple[SourcePackMaterial, ...],
) -> None:
    for material in materials:
        if (
            material.metadata.get("candidate_visible") is True
            and material.metadata.get("deliverable")
            and not material.metadata.get("ai_draft")
        ):
            raise SourcePackWorkspaceSeedError(
                "source_pack_candidate_visible_deliverable_requires_ai_draft:"
                f"{material.id}:missing=ai_draft"
            )


def generated_source_pack_workspace_seed_plan(
    task_family: TaskFamily,
    *,
    tenant_id: str,
) -> SourcePackWorkspaceSeedPlan | None:
    diagnostics = task_family.generation_diagnostics or {}
    if not is_generated_origin(diagnostics):
        return None

    case = case_repository.get_case(task_family.case_id)
    if case is None or case.source_pack_id is None:
        raise SourcePackWorkspaceSeedError("generated_source_pack_missing_for_task_family")
    pack = source_pack_repository.get_pack(case.source_pack_id)
    if pack is None or pack.tenant_id != tenant_id:
        raise SourcePackWorkspaceSeedError("generated_source_pack_not_found_for_tenant")
    if pack.status != "approved":
        raise SourcePackWorkspaceSeedError(f"generated_source_pack_not_approved:{pack.status}")
    return SourcePackWorkspaceSeedPlan(pack=pack, materials=_candidate_visible_materials(pack))


def frozen_instrument_workspace_seed_plan(
    instrument_snapshot: dict[str, Any],
    *,
    tenant_id: str,
) -> SourcePackWorkspaceSeedPlan:
    """Resolve a Workspace seed plan without re-reading mutable pack rows."""
    try:
        pack_payload = require_instrument_snapshot(instrument_snapshot)["pack"]
        if not isinstance(pack_payload, dict):
            raise SourcePackWorkspaceSeedError(
                "session_instrument_snapshot_malformed:pack"
            )
        pack_id = pack_payload.get("id")
        if not isinstance(pack_id, str) or not pack_id.strip():
            raise SourcePackWorkspaceSeedError(
                "workspace_instrument_source_pack_required"
            )
        materials_payload = pack_payload.get("materials")
        if not isinstance(materials_payload, list):
            raise SourcePackWorkspaceSeedError(
                "session_instrument_snapshot_malformed:pack_materials"
            )
        materials = [
            SourcePackMaterial(
                id=str(material["reference"]["material_id"]),
                title=str(material["title"]),
                content=str(material["content"]),
                metadata=dict(material.get("metadata") or {}),
            )
            for material in materials_payload
        ]
        pack = SourcePack(
            id=pack_id,
            tenant_id=tenant_id,
            title=str(pack_payload.get("title") or "Frozen session source pack"),
            description=str(pack_payload.get("description") or ""),
            materials=materials,
            status="approved",
        )
    except InstrumentSnapshotError as exc:
        raise SourcePackWorkspaceSeedError(str(exc)) from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise SourcePackWorkspaceSeedError(
            "session_instrument_snapshot_malformed:pack_materials"
        ) from exc
    return SourcePackWorkspaceSeedPlan(
        pack=pack,
        materials=_candidate_visible_materials(pack),
    )


def _material_workspace_title(material: SourcePackMaterial) -> str:
    metadata = material.metadata
    for key in ("path", "artifact_name"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    if material.title.strip():
        return material.title.strip()
    raise SourcePackWorkspaceSeedError(f"source_pack_material_title_required:{material.id}")


def _artifact_type_for_material(material: SourcePackMaterial, title: str) -> str:
    metadata_type = material.metadata.get("artifact_type")
    if isinstance(metadata_type, str) and metadata_type.strip():
        return metadata_type.strip()
    suffix = title.rsplit(".", 1)[-1].strip().lower() if "." in title else ""
    return suffix or "md"


def workspace_content_for_material(material: SourcePackMaterial) -> str | dict[str, Any]:
    # HTML formats seed their stored body; the write path validates it.
    if material.metadata.get("content_mode") in ("deck_html_v1", "output_html_v1", "source_html_v1"):
        return material.content
    presentation_type = material.metadata.get("presentation_type")
    if material.metadata.get("content_mode") == "document_v1":
        try:
            content = validate_document_v1(json.loads(material.content))
        except (CandidateWorkspaceDocumentError, json.JSONDecodeError) as exc:
            raise SourcePackWorkspaceSeedError(
                f"source_pack_material_document_invalid:{material.id}:{exc if isinstance(exc, CandidateWorkspaceDocumentError) else 'document_invalid'}"
            ) from exc
        if presentation_type is not None and content["presentation_type"] != presentation_type:
            raise SourcePackWorkspaceSeedError(
                f"source_pack_material_document_invalid:{material.id}:presentation_mismatch"
            )
        return content
    if presentation_type is None:
        return material.content
    try:
        return compile_document_v1(
            material.content,
            presentation_type=(
                presentation_type if isinstance(presentation_type, str) else None
            ),
            material_id=material.id,
        )
    except CandidateWorkspaceDocumentError as exc:
        raise SourcePackWorkspaceSeedError(
            f"source_pack_material_document_invalid:{material.id}:{exc}"
        ) from exc


def _missing_deliverable_selections(
    session_id: str,
    materials: tuple[SourcePackMaterial, ...],
    artifacts_by_material_id: dict[str, dict[str, Any]],
    events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    selected_keys = {
        str(payload["deliverable_key"])
        for event in events
        if event.get("event_type") == WORKSPACE_DELIVERABLE_SELECTION_EVENT
        and isinstance((payload := event.get("payload")), dict)
        and isinstance(payload.get("deliverable_key"), str)
        and payload["deliverable_key"]
    }
    events: list[dict[str, Any]] = []
    for material in materials:
        deliverable_key = material.metadata.get("deliverable")
        if (
            not isinstance(deliverable_key, str)
            or not deliverable_key
            or deliverable_key in selected_keys
        ):
            continue
        artifact = artifacts_by_material_id.get(material.id)
        if artifact is None or artifact.get("status") != "active":
            continue
        events.append(
            {
                "event_type": WORKSPACE_DELIVERABLE_SELECTION_EVENT,
                "producer_event_id": (
                    f"workspace-deliverable-seed:{session_id}:{deliverable_key}"
                ),
                "payload": {
                    "actor_type": "system",
                    "deliverable_key": deliverable_key,
                    "artifact_id": str(artifact["artifact_id"]),
                    "artifact_revision_id": str(artifact["latest_revision_id"]),
                },
            }
        )
        selected_keys.add(deliverable_key)
    return events


def _seed_artifacts_by_material(
    session_id: str,
    seed_plan: SourcePackWorkspaceSeedPlan,
) -> dict[str, dict[str, Any]]:
    existing_artifacts: dict[str, dict[str, Any]] = {}
    with get_session_for_current_tenant() as db:
        if db.get_bind().dialect.name == "postgresql":
            db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        artifacts, revisions = read_workspace_artifact_lineage(db, str(session_id), tenant_id=seed_plan.pack.tenant_id)
    for artifact in artifacts:
        try:
            origin_revision = artifact_origin(artifact, revisions.get(artifact["latest_revision_id"]), revisions.__getitem__)
        except (KeyError, WorkspaceConflictError) as exc:
            raise SourcePackWorkspaceSeedError(
                f"source_pack_workspace_lineage_broken:{artifact['artifact_id']}"
            ) from exc
        metadata = origin_revision.get("metadata")
        if not isinstance(metadata, dict):
            continue
        if str(metadata.get("source_pack_id") or "") != str(seed_plan.pack.id):
            continue
        material_id = metadata.get("material_id")
        if isinstance(material_id, str) and material_id:
            existing_artifacts[material_id] = artifact
    return existing_artifacts


def has_complete_workspace_seed(
    session_id: str,
    seed_plan: SourcePackWorkspaceSeedPlan,
    *,
    events: list[dict[str, Any]],
) -> bool:
    artifacts = _seed_artifacts_by_material(session_id, seed_plan)
    return all(
        (artifact := artifacts.get(material.id)) is not None
        and bool(material.metadata.get("ai_draft")) == (artifact.get("status") == "active")
        for material in seed_plan.materials
    ) and not _missing_deliverable_selections(session_id, seed_plan.materials, artifacts, events)


def seed_generated_source_pack_workspace(
    session_id: str,
    seed_plan: SourcePackWorkspaceSeedPlan,
) -> list[dict[str, Any]]:
    _require_candidate_deliverable_drafts(seed_plan.materials)
    existing_artifacts = _seed_artifacts_by_material(session_id, seed_plan)
    seeded: list[dict[str, Any]] = []
    for material in seed_plan.materials:
        title = _material_workspace_title(material)
        existing_artifact = existing_artifacts.get(material.id)
        if existing_artifact is not None:
            if bool(material.metadata.get("ai_draft")) != (
                existing_artifact.get("status") == "active"
            ):
                raise SourcePackWorkspaceSeedError(
                    f"source_pack_workspace_stale_seed:{material.id}"
                )
            continue
        try:
            refuse_retired_material(material.content, material.metadata, material.metadata.get("path") or material.title)
            if material.metadata.get("presentation_type") is not None and material.metadata.get("content_mode") not in {
                "deck_html_v1", "output_html_v1", "source_html_v1",
            }:
                raise SourcePackWorkspaceSeedError(f"format_retired:{title}: use convert_material before seeding")
        except ValueError as exc:
            raise SourcePackWorkspaceSeedError(str(exc)) from exc
        is_draft = bool(material.metadata.get("ai_draft"))
        artifact_metadata = {
            "path": title,
            "source_pack_id": str(seed_plan.pack.id),
            "material_id": material.id,
        }
        content_mode = material.metadata.get("content_mode")
        if isinstance(content_mode, str):
            artifact_metadata["content_mode"] = content_mode
        presentation_type = material.metadata.get("presentation_type")
        if isinstance(presentation_type, str):
            artifact_metadata["presentation_type"] = presentation_type
        artifact = workspace_service.create_artifact(
            session_id=str(session_id),
            artifact_type=_artifact_type_for_material(material, title),
            title=title,
            content=workspace_content_for_material(material),
            created_by_actor="assistant" if is_draft else "system",
            metadata=artifact_metadata,
            status="active" if is_draft else "source",
        )
        seeded.append(artifact)
        existing_artifacts[material.id] = artifact
    events = _missing_deliverable_selections(
        session_id, seed_plan.materials, existing_artifacts, session_repository.list_events(session_id),
    )
    if events:
        session_repository.append_events(session_id, events, producer="candidate_workspace_system")
    return seeded
