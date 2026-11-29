"""Shared publish gates for authoring and operator assignment copies."""
from datetime import datetime, timezone
from typing import Any
from uuid import UUID
from fastapi import HTTPException, status
from app.schemas.task_families import TaskFamily, TaskFamilyPublishRequest
from app.repositories.family_content import FamilyContent
from app.repositories.runtime import case_repository, source_pack_repository
from app.services.data_pack_validation import validate_data_pack, DataPackValidationError
from app.services.source_packs import AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN, GENERATED_SOURCE_PACK_APPROVER, generated_placeholder_material_titles, is_generated_origin
from app.services.task_quality import MIN_GROUNDING_COVERAGE_SCORE

_GOVERNANCE_GATE_FIELDS = {
    "integrity_ai_accommodation_policy": "integrity, AI-use, and accommodation policy",
    "retention_audit_policy": "retention and audit policy",
}


def _non_empty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_publish_gate(payload: TaskFamilyPublishRequest) -> tuple[dict | None, dict]:
    validity = (
        payload.validity_review.model_dump(mode="json", exclude_unset=True)
        if payload.validity_review is not None
        else None
    )

    if payload.governance_policy is None:
        raise HTTPException(status_code=400, detail="Governance / Configuration Gate policy is required before publish")

    governance = payload.governance_policy.model_dump(mode="json")
    governance_missing = [
        label
        for field, label in _GOVERNANCE_GATE_FIELDS.items()
        if not _non_empty_text(governance.get(field))
    ]
    if governance_missing:
        raise HTTPException(
            status_code=400,
            detail=f"Governance / Configuration Gate incomplete: {', '.join(governance_missing)}",
        )

    reviewed_at = datetime.now(timezone.utc).isoformat()
    if validity is not None:
        validity["reviewed_at"] = reviewed_at
    governance["locked_at"] = reviewed_at
    return validity, governance


def _grounding_coverage_score(generation_diagnostics: dict) -> float | None:
    raw = generation_diagnostics.get("grounding_coverage_score")
    if raw is None:
        return None
    try:
        score = float(raw)
    except (TypeError, ValueError):
        return None
    if score < 0 or score > 1:
        return None
    return score


def _generation_quality_failures(generation_diagnostics: dict) -> list[str]:
    failures: list[str] = []
    if not bool(generation_diagnostics.get("diversity_passed", False)):
        failures.append("variant diversity")
    if bool(generation_diagnostics.get("rubric_leakage_detected", False)):
        failures.append("rubric leakage")
    # The grounding heuristic targets generated-variant drift (prompts that
    # stop referencing the case's own files). Authored-manifest briefs
    # deliberately don't enumerate their workspace files, so the check
    # misfires on them; a human authored both sides (owner pick 2026-08-23).
    if (
        generation_diagnostics.get("source_pack_origin")
        == AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN
    ):
        return failures
    grounding_score = _grounding_coverage_score(generation_diagnostics)
    if grounding_score is None:
        failures.append("missing grounding coverage")
    elif grounding_score < MIN_GROUNDING_COVERAGE_SCORE:
        failures.append(f"grounding coverage below {MIN_GROUNDING_COVERAGE_SCORE:.2f}")
    return failures


def _present(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    return value is not None


def _generation_provenance_failures(generation_diagnostics: dict[str, Any], case_payload) -> list[str]:
    source_pack_backed = _present(generation_diagnostics.get("source_pack_id")) or case_payload.source_pack_id is not None
    if not source_pack_backed:
        return []

    failures: list[str] = []
    generated_source_pack = is_generated_origin(generation_diagnostics)
    authored_manifest = (
        generation_diagnostics.get("source_pack_origin")
        == AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN
    )
    if authored_manifest:
        forbidden_fields = {
            "model_trace": "model trace",
            "model_provider": "model provider",
            "model_id": "model id",
            "rubric_model_trace": "rubric model trace",
        }
        for field, label in forbidden_fields.items():
            if _present(generation_diagnostics.get(field)):
                failures.append(
                    f"authored provenance must not include {label}"
                )
    required_fields = {
        "source_pack_id": "source pack id",
        "source_pack_owner": "source pack owner",
        "source_pack_version": "source pack version",
        "assessment_format": "role/work assessment format",
        "review_decision": "review decision",
        "reviewed_by": "reviewer id",
        "reviewed_at": "review timestamp",
    }
    if not generated_source_pack:
        required_fields.update(
            {
                "source_pack_approved_by": "source pack approver",
                "source_pack_approved_at": "source pack approval time",
            }
        )
    for field, label in required_fields.items():
        if not _present(generation_diagnostics.get(field)):
            failures.append(label)

    if not generated_source_pack and generation_diagnostics.get("source_pack_status") != "approved":
        failures.append("approved source pack status")
    material_count = generation_diagnostics.get("source_pack_material_count")
    if not isinstance(material_count, int) or material_count <= 0:
        failures.append("source pack material count")
    if generation_diagnostics.get("review_decision") != "approve":
        failures.append("approved reviewer decision")
    return failures


def _generated_source_pack_live_publish_failure(
    task_family: TaskFamily,
    tenant_id: str,
    content: FamilyContent | None = None,
) -> str | None:
    generation_diagnostics = task_family.generation_diagnostics
    if not is_generated_origin(generation_diagnostics):
        return None
    case = content.case if content else case_repository.get_case(task_family.case_id)
    declared_pack_ids = []
    for index, attempt in enumerate(task_family.flow_config.attempts):
        pack_id = attempt.source_pack_id
        if pack_id is None and index == 0 and case is not None:
            pack_id = case.source_pack_id
        if pack_id is not None:
            declared_pack_ids.append(pack_id)
    if not declared_pack_ids:
        raw_pack_id = generation_diagnostics.get("source_pack_id")
        declared_pack_ids = [raw_pack_id] if _present(raw_pack_id) else []
    if not declared_pack_ids:
        return None
    for raw_pack_id in declared_pack_ids:
        try:
            pack_id = UUID(str(raw_pack_id))
        except (TypeError, ValueError):
            return (
                f"Generated source pack is not publish-eligible: source pack id {raw_pack_id} is invalid. "
                "Restore an approved source pack before publish."
            )
        pack = content.packs.get(pack_id) if content else source_pack_repository.get_pack(pack_id)
        if pack is None or pack.tenant_id != tenant_id:
            return (
                f"Generated source pack is not publish-eligible: source pack {pack_id} not found for this tenant. "
                "Restore an approved source pack before publish."
            )
        placeholder_materials = generated_placeholder_material_titles(pack)
        if placeholder_materials:
            return (
                "Generated source pack still has placeholder materials: "
                + ", ".join(placeholder_materials)
                + ". Replace the unreplaced materials with reviewed grounding before publish."
            )
        if pack.status != "approved":
            return (
                f"Generated source pack is not publish-eligible: source pack {pack.id} "
                f"status is {pack.status}. Approve the source pack after curation before publish."
            )
        if not pack.approved_by or pack.approved_by == GENERATED_SOURCE_PACK_APPROVER:
            approver = pack.approved_by or "no named approver"
            return (
                f"Generated source pack is not publish-eligible: source pack {pack.id} was approved by "
                f"{approver}, not a named human. A named curator must approve the source pack before publish."
            )
    return None



def validated_publication(existing_task_family, case_payload, payload, *, content=None):
    existing = existing_task_family.model_dump(mode="json")
    live_publish_failure = _generated_source_pack_live_publish_failure(
        existing_task_family,
        case_payload.tenant_id,
        content,
    )
    if live_publish_failure:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=live_publish_failure,
        )
    try:
        validate_data_pack(existing_task_family, tenant_id=case_payload.tenant_id, content=content,
                           catalog_quotes=True)
    except DataPackValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    generation_diagnostics = existing.get("generation_diagnostics") or {}
    generation_failures = _generation_quality_failures(generation_diagnostics)
    if generation_failures:
        raise HTTPException(
            status_code=400,
            detail=(
                "Task family blocked by generation diagnostics: "
                + ", ".join(generation_failures)
                + ". Run quality evaluation and regenerate variants."
            ),
        )
    generation_provenance_failures = _generation_provenance_failures(generation_diagnostics, case_payload)
    if generation_provenance_failures:
        raise HTTPException(
            status_code=400,
            detail=(
                "Task family blocked by generation provenance: "
                + ", ".join(generation_provenance_failures)
                + ". Review source pack, model trace, and human review decision before publish."
            ),
        )
    validity_review, governance_policy = _validate_publish_gate(payload)

    merged = {
        **existing,
        # model_dump leaves the scoring unit out; carry it so the published family keeps it.
        "scoring_unit": existing_task_family.scoring_unit,
        "status": "published",
        "template_lifecycle_status": "active",
        "validity_review": validity_review,
        "governance_policy": governance_policy,
    }
    return TaskFamily.model_validate(merged)
