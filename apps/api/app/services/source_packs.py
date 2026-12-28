from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.schemas.cases import (
    CaseSpec,
)
from app.schemas.source_packs import (
    SourcePack,
    SourcePackMaterial,
)
from app.schemas.task_families import (
    TaskFamily,
)
from app.repositories.runtime import source_pack_repository


class SourcePackGateError(ValueError):
    pass


GENERATED_SOURCE_PACK_APPROVER = "system:generator"
GENERATED_SOURCE_PACK_ORIGIN = "generator_intake"
AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN = "authored_manifest"
GOVERNED_DRAFT_SOURCE_PACK_ORIGINS = frozenset(
    {
        GENERATED_SOURCE_PACK_ORIGIN,
        AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN,
    }
)
GENERATED_SOURCE_PACK_PLACEHOLDER_KEY = "is_placeholder"
CUSTOMER_SUPPORT_BASELINE_TEMPLATE_ID = "tpl_customer_support_judgment"
CUSTOMER_SUPPORT_BASELINE_HTML_ARTIFACTS = {
    "customer_support_escalation_baseline_v1_1.html",
}


def persist_single_attempt_instrument_pack(
    *,
    task_family: TaskFamily,
    tenant_id: str,
    title: str,
    approved_by: str,
) -> tuple[TaskFamily, SourcePack]:
    """Persist and bind the real SourcePack required by a generated fixture."""
    flow_config = task_family.flow_config
    if flow_config.attempt_mode != "single_attempt" or len(flow_config.attempts) != 1:
        raise SourcePackGateError("single_attempt_instrument_pack_flow_required")
    if not task_family.variants:
        raise SourcePackGateError("single_attempt_instrument_pack_variant_required")
    attempt = flow_config.attempts[0]
    if attempt.source_pack_id is not None:
        existing = source_pack_repository.get_pack(attempt.source_pack_id)
        if existing is None or existing.tenant_id != tenant_id:
            raise SourcePackGateError("single_attempt_instrument_pack_not_found")
        return task_family, existing

    variant = task_family.variants[0]
    now = datetime.now(timezone.utc)
    pack = SourcePack(
        tenant_id=tenant_id,
        title=f"{title} — frozen assessment source pack",
        materials=[
            SourcePackMaterial(
                id="task_brief",
                title="task_brief.md",
                content=variant.prompt,
                metadata={
                    "candidate_visible": True,
                    "path": "task_brief.md",
                    "artifact_type": "md",
                    "flow_attempt_key": attempt.key,
                },
            )
        ],
        permissions={
            "allowed_for_generation": True,
            "synthetic_only": True,
            "source_pack_variant": attempt.pack_variant,
        },
        retention_ttl_days=90,
        status="approved",
        approved_by=approved_by,
        approved_at=now,
        created_at=now,
        updated_at=now,
    )
    source_pack_repository.save_pack(pack)
    bound_attempt = attempt.model_copy(
        update={
            "task_variant_id": variant.id,
            "source_pack_id": pack.id,
            "rubric_id": task_family.rubric_id,
        }
    )
    bound_family = task_family.model_copy(
        update={
            "flow_config": flow_config.model_copy(
                update={"attempts": [bound_attempt]}
            )
        }
    )
    return bound_family, pack


def is_generated_origin(generation_diagnostics: dict[str, Any]) -> bool:
    source_pack_origin = generation_diagnostics.get(
        "source_pack_origin"
    )
    return (
        isinstance(source_pack_origin, str)
        and source_pack_origin in GOVERNED_DRAFT_SOURCE_PACK_ORIGINS
        or generation_diagnostics.get("source_pack_approved_by")
        == GENERATED_SOURCE_PACK_APPROVER
    )


def _validate_synthetic_source_pack_contract(pack: SourcePack) -> None:
    required_permission_keys = {
        "source_pack_owner",
        "source_pack_version",
        "generation_notes",
        "allowed_ai_policy",
        "prohibited_assumptions",
        "known_failure_cases",
    }
    missing_permission_keys = sorted(key for key in required_permission_keys if not pack.permissions.get(key))
    material_ids = {material.id for material in pack.materials}
    missing_materials = sorted({"hidden_ground_truth", "ai_use_policy", "known_failure_cases"} - material_ids)
    if missing_permission_keys or missing_materials:
        missing = [*missing_permission_keys, *missing_materials]
        raise SourcePackGateError(
            "Synthetic source pack governance metadata required before generation: " + ", ".join(missing)
        )


def _validate_source_pack_generation_contract(
    pack: SourcePack,
) -> SourcePack:
    if pack.permissions.get("allowed_for_generation") is not True:
        raise SourcePackGateError("Source pack permissions do not allow generation")
    if pack.retention_ttl_days is None:
        raise SourcePackGateError("Source pack retention TTL is required before generation")
    if not pack.materials:
        raise SourcePackGateError("Source pack must include source materials before generation")
    if pack.source_type == "mock_assessment_data":
        _validate_synthetic_source_pack_contract(pack)
    return pack


def require_authored_source_pack_for_generation(
    case: CaseSpec,
    tenant_id: str,
    source_pack_id: UUID | None = None,
) -> SourcePack:
    pack_id = source_pack_id or case.source_pack_id
    if pack_id is None:
        raise SourcePackGateError("authored_source_pack_required")
    pack = source_pack_repository.get_pack(pack_id)
    if pack is None or pack.tenant_id != tenant_id:
        raise SourcePackGateError("Source pack not found for this tenant")
    if (
        pack.permissions.get("source_pack_origin")
        != AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN
    ):
        raise SourcePackGateError("authored_source_pack_origin_changed")
    if pack.status != "draft":
        raise SourcePackGateError("authored_source_pack_status_changed")
    return _validate_source_pack_generation_contract(pack)


def generated_placeholder_material_titles(pack: SourcePack) -> list[str]:
    titles: list[str] = []
    for material in pack.materials:
        if material.metadata.get(GENERATED_SOURCE_PACK_PLACEHOLDER_KEY) is True:
            titles.append(material.title or material.id)
    return titles


def is_customer_support_baseline_case(case: CaseSpec, template_id: str | None = None) -> bool:
    resolved_template_id = (template_id or case.simulator_template_id or "").strip()
    if resolved_template_id != CUSTOMER_SUPPORT_BASELINE_TEMPLATE_ID:
        return False
    return any(
        str(artifact.get("name") or artifact.get("source_id") or "").strip()
        in CUSTOMER_SUPPORT_BASELINE_HTML_ARTIFACTS
        for artifact in case.artifacts
    )


def require_source_pack_for_fixture_generation(
    case: CaseSpec,
    tenant_id: str,
    *,
    template_id: str | None = None,
    source_pack_id: UUID | None = None,
) -> SourcePack | None:
    baseline_case = is_customer_support_baseline_case(case, template_id)
    has_pack = source_pack_id is not None or case.source_pack_id is not None
    if not baseline_case and not has_pack:
        return None
    if baseline_case and not has_pack:
        raise SourcePackGateError("Approved mock_assessment_data source pack required before customer support baseline fixture generation")

    pack = source_pack_repository.get_pack(source_pack_id or case.source_pack_id)
    if pack is None or pack.tenant_id != tenant_id:
        raise SourcePackGateError("Source pack not found for this tenant")
    if (
        pack.permissions.get("source_pack_origin")
        == AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN
    ):
        raise SourcePackGateError(
            "authored_manifest source packs require generation_mode authored"
        )
    if pack.status != "approved":
        raise SourcePackGateError("Source pack must be approved before generation")
    _validate_source_pack_generation_contract(pack)
    if baseline_case and pack.source_type != "mock_assessment_data":
        raise SourcePackGateError("Customer support baseline fixture requires source_type=mock_assessment_data")
    return pack
