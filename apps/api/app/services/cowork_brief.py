"""Structured Cowork Workspace brief, grounded in the frozen session instrument.

The static brief fields are derived from ``CaseSpec`` + ``TaskFamily`` +
candidate-visible ``SourcePack`` materials and snapshotted into
``policy.cowork_brief`` so a mid-session authoring edit cannot drift a live
session's brief (D26). At read time, explicit candidate selections are projected
against active workspace artifacts and their frozen source-material lineage.
Reviewer-only material never contributes:
``candidate_visible_pack_materials`` (D14.1) is the only material source.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.schemas.source_packs import SourcePackMaterial
from app.schemas.task_families import TaskFamily
from app.schemas.cases import TaskVariant
from app.core.workspace_errors import WorkspaceConflictError
from app.services.candidate_workspace import workspace_service
from app.services.cowork_look import CoworkBriefError, snapshot_brief_look
from app.content.formats import format_spec, resolve_format
from app.projections.workspace_artifact_progress import (
    artifact_origin, deliverable_material, workspace_artifact_progress,
)
from app.repositories.runtime import (
    case_repository,
    session_repository,
    source_pack_repository,
)
from app.services.source_pack_workspace import (
    SourcePackWorkspaceSeedError,
    candidate_visible_pack_materials,
    frozen_instrument_workspace_seed_plan,
    workspace_content_for_material,
)


CANDIDATE_WORKSPACE_ARTIFACT_LINEAGE_CORRUPT = (
    "candidate_workspace_artifact_lineage_corrupt"
)
CANDIDATE_WORKSPACE_INSTRUMENT_UNAVAILABLE = (
    "candidate_workspace_instrument_unavailable"
)
WORKSPACE_DELIVERABLE_SELECTION_EVENT = (
    "workspace_deliverable_selection_changed"
)
CANDIDATE_WORKSPACE_INTEGRITY_DETAIL = (
    "Submission is unavailable due to a workspace data problem. "
    "Contact the program team."
)


class CoworkSubmissionGateError(CoworkBriefError):
    def __init__(
        self,
        code: str,
        *,
        detail: str | None = None,
        integrity_reason: str | None = None,
    ) -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code
        self.integrity_reason = integrity_reason


@dataclass(frozen=True)
class _BriefDeliverable:
    key: str
    label: str
    material_ids: frozenset[str]


@dataclass(frozen=True)
class _WorkspaceDeliverableArtifact:
    artifact_id: str
    title: str
    revision_id: str
    content_hash: str
    content: Any
    material_id: str | None
    format: str


@dataclass(frozen=True)
class _WorkspaceDeliverableSelection:
    artifact_id: str | None
    actor_type: str


@dataclass(frozen=True)
class SelectedCoworkDeliverable:
    key: str
    label: str
    artifact_id: str
    artifact_title: str
    revision_id: str
    content_hash: str
    content: Any
    format: str


def _brief_deliverable_definitions(
    variant: TaskVariant | None,
    visible_materials: list[SourcePackMaterial],
) -> list[_BriefDeliverable]:
    labels: dict[str, str] = {}
    material_ids_by_deliverable: dict[str, set[str]] = {}
    for material in visible_materials:
        key = material.metadata.get("deliverable")
        if not isinstance(key, str) or not key:
            continue
        material_ids_by_deliverable.setdefault(key, set()).add(material.id)
        deliverable_label = material.metadata.get("deliverable_label")
        if not isinstance(deliverable_label, str) or not deliverable_label.strip():
            raise CoworkBriefError(
                f"cowork_brief_deliverable_label_required:{material.id}"
            )
        if key not in labels:
            labels[key] = deliverable_label.strip()

    ordered = [key for key in (variant.deliverables if variant else []) if key in labels]
    for key in labels:
        if key not in ordered:
            ordered.append(key)
    return [
        _BriefDeliverable(
            key=key,
            label=labels[key],
            material_ids=frozenset(material_ids_by_deliverable[key]),
        )
        for key in ordered
    ]


def _brief_deliverables(
    variant: TaskVariant | None,
    visible_materials: list[SourcePackMaterial],
) -> list[dict[str, Any]]:
    """Deliverable checklist rows from candidate-visible deliverable materials.

    A candidate-visible material that carries a ``deliverable`` metadata key
    (the AI-draft starting points) contributes one row using its curated human
    ``deliverable_label``. Rows follow the variant's declared deliverable order,
    then any remaining deliverable materials in pack order.
    """
    definitions = _brief_deliverable_definitions(variant, visible_materials)
    return [
        {
            "key": deliverable.key,
            "label": deliverable.label,
            "done": False,
        }
        for deliverable in definitions
    ]


def _brief_primary_source(
    visible_materials: list[SourcePackMaterial],
) -> dict[str, str] | None:
    primary_sources = [
        material
        for material in visible_materials
        if material.metadata.get("primary_source") is True
    ]
    if len(primary_sources) > 1:
        raise CoworkBriefError("cowork_brief_primary_source_multiple")
    if not primary_sources:
        return None
    material = primary_sources[0]
    label = material.metadata.get("primary_source_label")
    if not isinstance(label, str) or not label.strip():
        raise CoworkBriefError(
            f"cowork_brief_primary_source_label_required:{material.id}"
        )
    return {"material_id": material.id, "label": label.strip()}


def cowork_selection_stream_position(events: list[dict[str, Any]]) -> int | None:
    return max(
        (event["stream_position"] for event in events
         if event["event_type"] == WORKSPACE_DELIVERABLE_SELECTION_EVENT),
        default=None,
    )


def _selection_projection(
    events: list[dict[str, Any]],
) -> dict[str, _WorkspaceDeliverableSelection]:
    selections: dict[str, _WorkspaceDeliverableSelection] = {}
    for event in events:
        if event.get("event_type") != WORKSPACE_DELIVERABLE_SELECTION_EVENT:
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict):
            raise WorkspaceConflictError(
                "candidate_workspace_deliverable_selection_malformed"
            )
        deliverable_key = payload.get("deliverable_key")
        artifact_id = payload.get("artifact_id")
        artifact_revision_id = payload.get("artifact_revision_id")
        actor_source = (
            event.get("actor"),
            payload.get("actor_type"),
            event.get("producer"),
        )
        if (
            not isinstance(deliverable_key, str)
            or not deliverable_key
            or (artifact_id is not None and not isinstance(artifact_id, str))
            or (
                artifact_revision_id is not None
                and not isinstance(artifact_revision_id, str)
            )
            or actor_source
            not in {
                ("candidate", "candidate", "candidate_workspace"),
                ("system", "system", "candidate_workspace_system"),
            }
        ):
            raise WorkspaceConflictError(
                "candidate_workspace_deliverable_selection_malformed"
            )
        if artifact_id is not None and not artifact_revision_id:
            raise WorkspaceConflictError(
                "candidate_workspace_deliverable_selection_malformed"
            )
        if artifact_id is not None and any(
            key != deliverable_key and selection.artifact_id == artifact_id
            for key, selection in selections.items()
        ):
            # Old and concurrent link calls can persist conflicting selections.
            continue
        selections[deliverable_key] = _WorkspaceDeliverableSelection(
            artifact_id=artifact_id,
            actor_type=str(payload["actor_type"]),
        )
    return selections


def _required_deliverable_context(
    instrument_snapshot: dict[str, Any],
    *,
    tenant_id: str,
) -> tuple[Any, list[_BriefDeliverable], dict[str, SourcePackMaterial]]:
    if not isinstance(instrument_snapshot, dict) or not instrument_snapshot:
        raise CoworkSubmissionGateError(
            CANDIDATE_WORKSPACE_INSTRUMENT_UNAVAILABLE,
            detail=CANDIDATE_WORKSPACE_INTEGRITY_DETAIL,
        )
    try:
        seed_plan = frozen_instrument_workspace_seed_plan(
            instrument_snapshot,
            tenant_id=tenant_id,
        )
        variant = TaskVariant.model_validate(instrument_snapshot.get("variant"))
        deliverables = _brief_deliverable_definitions(
            variant,
            list(seed_plan.materials),
        )
    except (SourcePackWorkspaceSeedError, CoworkBriefError, TypeError, ValueError) as exc:
        raise CoworkSubmissionGateError(
            CANDIDATE_WORKSPACE_ARTIFACT_LINEAGE_CORRUPT,
            detail=CANDIDATE_WORKSPACE_INTEGRITY_DETAIL,
            integrity_reason="malformed_instrument_snapshot",
        ) from exc
    if not deliverables:
        raise CoworkSubmissionGateError(
            CANDIDATE_WORKSPACE_ARTIFACT_LINEAGE_CORRUPT,
            detail=CANDIDATE_WORKSPACE_INTEGRITY_DETAIL,
            integrity_reason="malformed_instrument_snapshot",
        )
    required_materials = {
        material.id: material
        for material in seed_plan.materials
        if any(material.id in deliverable.material_ids for deliverable in deliverables)
    }
    return seed_plan, deliverables, required_materials


_LINEAGE_ERRORS = (KeyError, TypeError, SourcePackWorkspaceSeedError, WorkspaceConflictError)


def _lineage_error(exc: Exception) -> CoworkSubmissionGateError:
    reason = str(exc)
    return CoworkSubmissionGateError(
        CANDIDATE_WORKSPACE_ARTIFACT_LINEAGE_CORRUPT,
        detail=CANDIDATE_WORKSPACE_INTEGRITY_DETAIL,
        integrity_reason=reason if isinstance(exc, WorkspaceConflictError)
        and reason == "artifact_seed_mismatch" else "artifact_lineage_broken",
    )


def _workspace_deliverable_artifacts(
    session_id: str,
    *,
    source_pack_id: str,
    required_materials: dict[str, SourcePackMaterial],
) -> list[_WorkspaceDeliverableArtifact]:
    artifacts: list[_WorkspaceDeliverableArtifact] = []
    try:
        for artifact in workspace_service.list_artifacts(session_id):
            if artifact.get("status") not in {"active", "candidate_owned"}:
                continue
            artifact_id = str(artifact["artifact_id"])
            latest_revision_id = str(artifact["latest_revision_id"])
            latest_revision = artifact["latest_revision"]
            origin = artifact_origin(artifact, latest_revision, workspace_service.get_revision)
            eligible, material_id = deliverable_material(origin, source_pack_id, required_materials)
            if not eligible:
                continue
            if material_id is not None and origin.get("content") != workspace_content_for_material(required_materials[material_id]):
                raise WorkspaceConflictError("artifact_seed_mismatch")
            artifacts.append(
                _WorkspaceDeliverableArtifact(
                    artifact_id=artifact_id,
                    title=str(artifact.get("title") or "Deliverable"),
                    revision_id=latest_revision_id,
                    content_hash=str(latest_revision.get("content_hash") or ""),
                    content=latest_revision.get("content"),
                    material_id=material_id,
                    format=resolve_format(artifact, latest_revision).format_id,
                )
            )
        return artifacts
    except _LINEAGE_ERRORS as exc:
        raise _lineage_error(exc) from exc


def cowork_deliverable_progress(
    instrument_snapshot: dict[str, Any],
    *,
    session_id: str,
    tenant_id: str,
    events: list[dict[str, Any]] | None = None,
    progress_poll: bool = False,
) -> list[dict[str, Any]]:
    seed_plan, deliverables, required_materials = _required_deliverable_context(
        instrument_snapshot,
        tenant_id=tenant_id,
    )
    source_pack_id = str(seed_plan.pack.id)
    if progress_poll:
        try:
            artifacts, titles = workspace_artifact_progress(
                session_id, tenant_id=tenant_id, source_pack_id=source_pack_id,
                material_ids=required_materials,
                seed_content=lambda material_id: workspace_content_for_material(required_materials[material_id]),
            )
        except _LINEAGE_ERRORS as exc:
            raise _lineage_error(exc) from exc
    else:
        artifacts = _workspace_deliverable_artifacts(
            session_id, source_pack_id=source_pack_id, required_materials=required_materials,
        )
        titles = {artifact.artifact_id: artifact.title for artifact in artifacts}
    try:
        selections = _selection_projection(
            events if events is not None else session_repository.list_events(session_id)
        )
    except WorkspaceConflictError as exc:
        raise CoworkSubmissionGateError(
            CANDIDATE_WORKSPACE_ARTIFACT_LINEAGE_CORRUPT,
            detail=CANDIDATE_WORKSPACE_INTEGRITY_DETAIL,
            integrity_reason="candidate_workspace_deliverable_selection_malformed",
        ) from exc
    known_keys = {deliverable.key for deliverable in deliverables}
    if not set(selections).issubset(known_keys):
        raise CoworkSubmissionGateError(
            CANDIDATE_WORKSPACE_ARTIFACT_LINEAGE_CORRUPT,
            detail=CANDIDATE_WORKSPACE_INTEGRITY_DETAIL,
            integrity_reason="candidate_workspace_deliverable_selection_malformed",
        )
    selected_ids = {
        selection.artifact_id
        for selection in selections.values()
        if selection.artifact_id
    }

    rows: list[dict[str, Any]] = []
    for deliverable in deliverables:
        projected_selection = selections.get(deliverable.key)
        selected_artifact_id = (
            projected_selection.artifact_id
            if projected_selection is not None
            else None
        )
        matching = [
            artifact
            for artifact in artifacts
            if (
                artifact.material_id is None
                or artifact.material_id in deliverable.material_ids
            )
        ]
        eligible = [
            artifact for artifact in matching
            if (
                artifact.artifact_id == selected_artifact_id
                or artifact.artifact_id not in selected_ids
            )
        ]
        selected_title = titles.get(selected_artifact_id) if selected_artifact_id else None
        if not progress_poll and selected_artifact_id and selected_title is None:
            try:
                stale = workspace_service.get_artifact(selected_artifact_id)
            except WorkspaceConflictError:
                stale = None
            if stale is not None and str(stale.get("session_id")) == session_id:
                selected_title = str(stale.get("title") or "Deliverable")
        rows.append(
            {
                "key": deliverable.key,
                "label": deliverable.label,
                "selected_artifact_id": selected_artifact_id,
                "selected_artifact_title": selected_title,
                "eligible_artifact_ids": [
                    artifact.artifact_id for artifact in eligible
                ],
                "linked_elsewhere": [
                    {"artifact_id": artifact.artifact_id, "deliverable_key": key}
                    for artifact in matching
                    for key, selection in selections.items()
                    if key != deliverable.key and selection.artifact_id == artifact.artifact_id
                ],
            }
        )
    return rows


def select_cowork_deliverable_artifact(
    instrument_snapshot: dict[str, Any],
    *,
    session_id: str,
    tenant_id: str,
    deliverable_key: str,
    artifact_id: str | None,
) -> dict[str, Any]:
    rows = cowork_deliverable_progress(
        instrument_snapshot,
        session_id=session_id,
        tenant_id=tenant_id,
    )
    row = next((item for item in rows if item["key"] == deliverable_key), None)
    if row is None:
        raise WorkspaceConflictError("candidate_workspace_deliverable_key_invalid")
    if artifact_id is not None:
        try:
            artifact = workspace_service.get_artifact(artifact_id)
        except WorkspaceConflictError as exc:
            raise WorkspaceConflictError("artifact_not_found") from exc
        if (
            str(artifact.get("session_id")) != session_id
            or str(artifact.get("tenant_id")) != tenant_id
        ):
            raise WorkspaceConflictError("artifact_not_found")
        if artifact_id not in row["eligible_artifact_ids"]:
            raise WorkspaceConflictError(
                "candidate_workspace_deliverable_artifact_ineligible"
            )
        revision_id = str(artifact["latest_revision_id"])
    else:
        revision_id = None
    current_selection = _selection_projection(
        session_repository.list_events(session_id)
    ).get(deliverable_key)
    if (
        row["selected_artifact_id"] == artifact_id
        and current_selection is not None
        and current_selection.actor_type == "candidate"
    ):
        return row

    def require_mutable_selection(session: Any, events: list[dict[str, Any]]) -> None:
        from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
        from app.repositories.session_clock import TIME_EXPIRED_DETAIL, session_time_expired

        if session is None or session.tenant_id != tenant_id:
            raise WorkspaceConflictError("session_not_found")
        if session.status not in CANDIDATE_MUTABLE_SESSION_STATUSES:
            raise WorkspaceConflictError("candidate_workspace_mutation_closed")
        if session_time_expired(session, events=events):
            raise WorkspaceConflictError(TIME_EXPIRED_DETAIL)

    session_repository.append_events(
        session_id,
        [
            {
                "event_type": WORKSPACE_DELIVERABLE_SELECTION_EVENT,
                "payload": {
                    "actor_type": "candidate",
                    "deliverable_key": deliverable_key,
                    "artifact_id": artifact_id,
                    "artifact_revision_id": revision_id,
                },
            }
        ],
        producer="candidate_workspace",
        session_guard=require_mutable_selection,
    )
    row = next(
        item
        for item in cowork_deliverable_progress(
            instrument_snapshot,
            session_id=session_id,
            tenant_id=tenant_id,
        )
        if item["key"] == deliverable_key
    )
    if row["selected_artifact_id"] != artifact_id:
        raise WorkspaceConflictError(
            "candidate_workspace_deliverable_artifact_ineligible"
        )
    return row


def compute_cowork_brief(task_family: TaskFamily, *, tenant_id: str) -> dict[str, Any]:
    """Compute the frozen cowork brief for a candidate-workspace session.

    Raises :class:`CoworkBriefError` when the authoring content required to build a
    brief (case, source pack) cannot be resolved for the tenant — surfaced as an
    explicit failure rather than a silent neutral default (rule 6).
    """
    case = case_repository.get_case(task_family.case_id)
    if case is None:
        raise CoworkBriefError("cowork_brief_case_missing_for_task_family")
    if case.source_pack_id is None:
        raise CoworkBriefError("cowork_brief_source_pack_missing_for_case")
    pack = source_pack_repository.get_pack(case.source_pack_id)
    if pack is None or pack.tenant_id != tenant_id:
        raise CoworkBriefError("cowork_brief_source_pack_not_found_for_tenant")

    variant = task_family.variants[0] if task_family.variants else None
    visible_materials = candidate_visible_pack_materials(pack)
    brief = {
        # B1 decision (2026-07-25): no structured source; breadcrumb stays empty.
        "project": "",
        "title": case.title,
        "objective": variant.prompt if variant is not None else "",
        "deliverables": _brief_deliverables(variant, visible_materials),
    }
    primary_source = _brief_primary_source(visible_materials)
    if primary_source is not None:
        brief["primary_source"] = primary_source
    return brief


def compute_cowork_brief_from_snapshot(
    instrument_snapshot: dict[str, Any],
    *,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Build the static brief; cowork_deliverable_progress projects dynamic selection."""
    case_payload = instrument_snapshot.get("case")
    variant_payload = instrument_snapshot.get("variant")
    pack_payload = instrument_snapshot.get("pack")
    if not isinstance(case_payload, dict):
        raise CoworkBriefError("cowork_brief_snapshot_case_missing")
    if not isinstance(variant_payload, dict):
        raise CoworkBriefError("cowork_brief_snapshot_variant_missing")
    if not isinstance(pack_payload, dict):
        raise CoworkBriefError("cowork_brief_snapshot_pack_missing")
    materials_payload = pack_payload.get("materials")
    if not isinstance(materials_payload, list):
        raise CoworkBriefError("cowork_brief_snapshot_materials_missing")

    try:
        variant = TaskVariant.model_validate(variant_payload)
        materials = [
            SourcePackMaterial(
                id=str(material["reference"]["material_id"]),
                title=str(material["title"]),
                content=str(material["content"]),
                metadata=dict(material.get("metadata") or {}),
            )
            for material in materials_payload
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise CoworkBriefError("cowork_brief_snapshot_malformed") from exc

    visible_materials: list[SourcePackMaterial] = []
    for material in materials:
        flag = material.metadata.get("candidate_visible")
        if not isinstance(flag, bool):
            raise CoworkBriefError(
                f"cowork_brief_material_missing_candidate_visible_flag:{material.id}"
            )
        if flag:
            visible_materials.append(material)

    title = case_payload.get("title")
    if not isinstance(title, str) or not title.strip():
        raise CoworkBriefError("cowork_brief_snapshot_case_title_missing")
    source_pack_id = pack_payload.get("id")
    if not isinstance(source_pack_id, str) or not source_pack_id.strip():
        raise CoworkBriefError("cowork_brief_snapshot_pack_id_missing")
    brief = {
        # B1 decision (2026-07-25): no structured source; breadcrumb stays empty.
        "project": "",
        "title": title,
        "objective": variant.prompt,
        "deliverables": _brief_deliverables(variant, visible_materials),
    }
    primary_source = _brief_primary_source(visible_materials)
    if primary_source is not None:
        brief["primary_source"] = primary_source
    brief.update(snapshot_brief_look(instrument_snapshot))
    return brief


def select_cowork_submission_deliverables(
    instrument_snapshot: dict[str, Any],
    *,
    session_id: str,
    tenant_id: str,
    events: list[dict[str, Any]] | None = None,
) -> list[SelectedCoworkDeliverable]:
    selected = select_cowork_submission_snapshot(
        instrument_snapshot,
        session_id=session_id,
        tenant_id=tenant_id,
        events=events,
    )
    _, deliverables, _ = _required_deliverable_context(
        instrument_snapshot,
        tenant_id=tenant_id,
    )
    if len(selected) != len(deliverables):
        raise CoworkSubmissionGateError("candidate_workspace_deliverable_unlinked")
    if len({item.artifact_id for item in selected}) != len(selected):
        raise CoworkSubmissionGateError("candidate_workspace_deliverable_duplicate")
    return selected


def select_cowork_submission_snapshot(
    instrument_snapshot: dict[str, Any],
    *,
    session_id: str,
    tenant_id: str,
    events: list[dict[str, Any]] | None = None,
) -> list[SelectedCoworkDeliverable]:
    """Freeze every linked, eligible file as it stands, including seeded drafts."""
    seed_plan, deliverables, required_materials = _required_deliverable_context(
        instrument_snapshot,
        tenant_id=tenant_id,
    )
    artifacts = _workspace_deliverable_artifacts(
        session_id,
        source_pack_id=str(seed_plan.pack.id),
        required_materials=required_materials,
    )
    progress = cowork_deliverable_progress(
        instrument_snapshot,
        session_id=session_id,
        tenant_id=tenant_id,
        events=events,
    )
    artifacts_by_id = {artifact.artifact_id: artifact for artifact in artifacts}
    labels_by_key = {deliverable.key: deliverable.label for deliverable in deliverables}
    selected: list[SelectedCoworkDeliverable] = []
    for row in progress:
        if row["selected_artifact_id"] not in row["eligible_artifact_ids"]:
            continue
        artifact = artifacts_by_id.get(str(row["selected_artifact_id"]))
        if artifact is None:
            continue
        selected.append(
            SelectedCoworkDeliverable(
                key=str(row["key"]),
                label=labels_by_key[str(row["key"])],
                artifact_id=artifact.artifact_id,
                artifact_title=artifact.title,
                revision_id=artifact.revision_id,
                content_hash=artifact.content_hash,
                content=artifact.content,
                format=artifact.format,
            )
        )
    return selected


def render_cowork_submission(
    deliverables: list[SelectedCoworkDeliverable],
) -> str:
    sections: list[str] = []
    for deliverable in deliverables:
        rendered = format_spec(deliverable.format).submission_markdown(deliverable.content)
        sections.append(
            f"## Deliverable: {deliverable.label}\n\n"
            f"### Artifact: {deliverable.artifact_title}\n\n{rendered}"
        )
    return "\n\n".join(sections)
