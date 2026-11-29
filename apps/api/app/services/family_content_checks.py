"""Content checks shared by published-family activation, generation and scenario bundles."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.models.assessments import AssessmentRunModel
from app.projections.scoring_input import candidate_capability_manifest
from app.services.cowork_brief import compute_cowork_brief_from_snapshot
from app.services.data_pack_validation import validate_data_pack
from app.services.instrument_snapshot import build_instrument_snapshot
from app.services.source_pack_workspace import frozen_instrument_workspace_seed_plan, workspace_content_for_material
from app.services.source_packs import GOVERNED_DRAFT_SOURCE_PACK_ORIGINS


def open_runs_blocking(db, tenant_id: str, task_family_id: UUID, attempt_keys: list[str]) -> list[str]:
    """Return ids of open runs that use an attempt key the new content drops."""
    open_runs = db.scalars(select(AssessmentRunModel).where(
        AssessmentRunModel.organization_id == tenant_id,
        AssessmentRunModel.task_family_id == str(task_family_id),
        AssessmentRunModel.status != "closed",
    ))
    return sorted(run.id for run in open_runs if set(run.attempt_keys) - set(attempt_keys))


def reuse_variant_ids(existing_variants, generated_family) -> tuple[list[Any], dict[str, list[str]]]:
    """Keep persisted variant ids by position; map authored attempt ids to them."""
    variants = []
    variant_ids = {}
    for index, variant in enumerate(generated_family.variants):
        persisted_id = existing_variants[index].id if index < len(existing_variants) else variant.id
        variant_ids[str(variant.id)] = str(persisted_id)
        variants.append(variant.model_copy(update={"id": persisted_id}))
    attempt_variant_ids = {
        key: [variant_ids[value] for value in values]
        for key, values in generated_family.generation_diagnostics["authored_attempt_variant_ids"].items()
    }
    return variants, attempt_variant_ids


def check_instrument(family, *, tenant_id: str, content) -> None:
    """Run the data-pack, price-catalog and frozen-instrument checks on prospective content."""
    validate_data_pack(family, tenant_id=tenant_id, content=content, catalog_quotes=True)
    for attempt in family.flow_config.attempts:
        snapshot = build_instrument_snapshot(family, tenant_id=tenant_id,
            attempt_key=attempt.key, content=content)
        compute_cowork_brief_from_snapshot(snapshot)
        candidate_capability_manifest(snapshot, workspace_runtime="candidate_workspace",
            direct_edit_capability_version="1.0")
        seed_plan = frozen_instrument_workspace_seed_plan(snapshot, tenant_id=tenant_id)
        for material in seed_plan.materials:
            workspace_content_for_material(material)


def source_pack_approval_failure(pack) -> str | None:
    if not pack.materials:
        return "Source pack must include materials before approval"
    if pack.permissions.get("allowed_for_generation") is not True:
        return "Source pack permissions must allow generation before approval"
    if pack.retention_ttl_days is None:
        return "Source pack retention TTL is required"
    return None


def source_pack_lineage_diagnostics(source_pack) -> dict[str, Any]:
    permissions = source_pack.permissions or {}
    diagnostics: dict[str, Any] = {
        "source_pack_id": str(source_pack.id),
        "source_pack_status": source_pack.status,
        "source_pack_material_count": len(source_pack.materials),
        "source_pack_owner": permissions.get("source_pack_owner"),
        "source_pack_version": permissions.get("source_pack_version"),
        "source_pack_approved_by": source_pack.approved_by,
        "source_pack_approved_at": source_pack.approved_at.isoformat() if source_pack.approved_at else None,
        "source_pack_review_note": source_pack.review_note,
        "synthetic_source_pack": bool(permissions.get("synthetic_only")),
    }
    source_pack_origin = permissions.get("source_pack_origin")
    if (
        isinstance(source_pack_origin, str)
        and source_pack_origin in GOVERNED_DRAFT_SOURCE_PACK_ORIGINS
    ):
        diagnostics["source_pack_origin"] = source_pack_origin
    return diagnostics
