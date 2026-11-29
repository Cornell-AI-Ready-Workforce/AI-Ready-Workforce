from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.core.security import UserContext
from app.schemas.intake import (
    BusinessContextPack,
    IntakeDraftTaskFamilyRequest,
)
from app.schemas.cases import (
    CaseSpec,
)
from app.schemas.jobs import (
    JobAccepted,
)
from app.schemas.source_packs import (
    SourcePack,
    SourcePackMaterial,
)
from app.schemas.task_families import (
    NEW_FAMILY_MATERIAL_FORMATS,
    NewTaskFamilyFlowConfig,
)
from app.services.jobs import submit_job
from app.repositories.runtime import case_repository, source_pack_repository
from app.services.case_blueprints import (
    BLOCK_INDEX,
    TOOL_INDEX,
    validate_case_blueprint,
)
from app.services.source_packs import (
    AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN,
    GENERATED_SOURCE_PACK_ORIGIN,
    GENERATED_SOURCE_PACK_PLACEHOLDER_KEY,
    require_authored_source_pack_for_generation,
    require_source_pack_for_generation,
)


WS6_GENERATED_SOURCE_PACK_OWNER = "AI-Ready Workforce WS6 generator"
WS6_GENERATED_SOURCE_PACK_VERSION = "ws10-worker-synthesis-v2"
AUTHORED_MANIFEST_SOURCE_PACK_OWNER = "AI-Ready Workforce authored manifest"
AUTHORED_MANIFEST_SOURCE_PACK_VERSION = "authored-manifest-v1"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _slug(value: str, *, fallback: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", value.strip().lower())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned[:64] or fallback


def _artifact_type(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower()


def _tool_ids(pack: BusinessContextPack) -> list[str]:
    raw_tools = (
        pack.role_context.get("tools")
        if isinstance(pack.role_context, dict)
        else None
    )
    if not isinstance(raw_tools, list) or not raw_tools:
        raise ValueError("business_context_tools_required")
    declared_tools = list(
        dict.fromkeys(str(tool).strip() for tool in raw_tools if str(tool).strip())
    )
    if not declared_tools:
        raise ValueError("business_context_tools_required")
    unknown_tools = [tool for tool in declared_tools if tool not in TOOL_INDEX]
    if unknown_tools:
        raise ValueError(f"unknown_tool:{unknown_tools[0]}")
    return declared_tools


def _intake_primary_block_id(
    pack: BusinessContextPack,
) -> str:
    raw_block_id = pack.constraints.get("primary_block_id")
    if not isinstance(raw_block_id, str) or not raw_block_id.strip():
        raise ValueError("business_context_primary_block_required")
    block_id = raw_block_id.strip()
    block = BLOCK_INDEX.get(block_id)
    if block is None:
        raise ValueError(f"unknown_block:{block_id}")
    if block.block_type != "primary":
        raise ValueError(f"primary_block_required:{block_id}")
    return block_id


def _candidate_artifacts(pack: BusinessContextPack) -> list[dict[str, Any]]:
    return [
        {
            "type": _artifact_type(material.name),
            "name": material.name,
            "description": material.hint,
            "source": "ws6_employer_intake",
        }
        for material in pack.materials_hints
    ]


def _source_pack_materials(pack: BusinessContextPack) -> list[SourcePackMaterial]:
    materials = [
        SourcePackMaterial(
            id="stakeholder_brief",
            title="Employer intake brief",
            content="Synthesis did not complete; the role-grounded employer brief is not available.",
            metadata={
                "candidate_visible": True,
                "source": "ws6_intake",
                GENERATED_SOURCE_PACK_PLACEHOLDER_KEY: True,
            },
        ),
        SourcePackMaterial(
            id="materials_plan",
            title="Draft materials plan",
            content=(
                "; ".join(
                    f"{material.name}: {material.hint}"
                    for material in pack.materials_hints
                )
                or "Curator should attach synthetic role materials before publish."
            ),
            metadata={
                "candidate_visible": False,
                "source": "ws6_intake",
                GENERATED_SOURCE_PACK_PLACEHOLDER_KEY: True,
            },
        ),
        SourcePackMaterial(
            id="hidden_ground_truth",
            title="Reviewer-only grounding notes",
            content=(
                "Curator must replace this draft note with reviewed expected evidence, traps, "
                "and escalation criteria before any publish decision."
            ),
            metadata={
                "candidate_visible": False,
                "visibility": "staff_only",
                GENERATED_SOURCE_PACK_PLACEHOLDER_KEY: True,
            },
        ),
        SourcePackMaterial(
            id="ai_use_policy",
            title="AI-use policy",
            content="Built-in AI Assistant may support drafting; candidate must verify claims against provided materials.",
            metadata={"candidate_visible": True, "policy": "ai_use"},
        ),
        SourcePackMaterial(
            id="known_failure_cases",
            title="Known failure cases",
            content="Synthesis did not complete; reviewer failure cases are not available.",
            metadata={
                "candidate_visible": False,
                "visibility": "staff_and_reviewer",
                GENERATED_SOURCE_PACK_PLACEHOLDER_KEY: True,
            },
        ),
    ]
    for index, material in enumerate(pack.materials_hints, start=1):
        materials.append(
            SourcePackMaterial(
                id=_slug(material.name, fallback=f"intake_material_{index}"),
                title=material.name,
                content=material.hint,
                metadata={
                    "candidate_visible": True,
                    "artifact_name": material.name,
                    "artifact_type": _artifact_type(material.name),
                    GENERATED_SOURCE_PACK_PLACEHOLDER_KEY: True,
                },
            )
        )
    return materials


def _material_synthesis_context(pack: BusinessContextPack) -> dict[str, Any]:
    return {
        "role_focus": pack.role_focus,
        "role_context": pack.role_context,
        "job_description": pack.job_description,
        "core_task_description": pack.core_task_description,
        "materials_hints": [
            material.model_dump(mode="json")
            for material in pack.materials_hints
        ],
    }


def _build_source_pack(
    pack: BusinessContextPack,
    user: UserContext,
    *,
    pack_variant: str,
    source_pack_origin: str = GENERATED_SOURCE_PACK_ORIGIN,
) -> SourcePack:
    now = _now()
    authored = source_pack_origin == AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN
    permissions = {
        "allowed_for_generation": True,
        "synthetic_only": True,
        "source_pack_owner": (
            AUTHORED_MANIFEST_SOURCE_PACK_OWNER
            if authored
            else WS6_GENERATED_SOURCE_PACK_OWNER
        ),
        "source_pack_version": (
            AUTHORED_MANIFEST_SOURCE_PACK_VERSION
            if authored
            else WS6_GENERATED_SOURCE_PACK_VERSION
        ),
        "generation_notes": (
            "Authored briefs, variants, and rubric supplied inline; source-pack "
            "materials remain placeholders until curate-sync."
            if authored
            else "Built from stored WS6 employer intake; no real employer records included."
        ),
        "allowed_ai_policy": "Built-in AI Assistant only; generated task drafts require curator approval.",
        "prohibited_assumptions": [
            "Do not treat unreviewed generated materials as validated.",
            "Do not publish without source-pack and task-family curation.",
        ],
        "known_failure_cases": [
            "Synthesis did not complete; reviewer failure cases are pending.",
        ],
        "context_pack_id": str(pack.id),
        "source_pack_origin": source_pack_origin,
        "source_pack_variant": pack_variant,
    }
    if not authored:
        permissions["material_synthesis_context"] = _material_synthesis_context(
            pack
        )
    return SourcePack(
        tenant_id=user.tenant_id,
        title=(
            f"{pack.name} authored source-pack scaffold"
            if authored
            else f"{pack.name} generated source pack"
        ),
        description=(
            "Synthetic source-pack scaffold created for inline authored content. "
            "Placeholder materials require curate-sync before review and publish."
            if authored
            else (
                "Synthetic source-pack plan created from the WS6 employer intake. "
                "Generated drafts remain curator-only until review and publish gates pass."
            )
        ),
        source_type="mock_assessment_data",
        materials=_source_pack_materials(pack),
        permissions=permissions,
        retention_ttl_days=int(pack.constraints.get("retention_ttl_days", 90))
        if isinstance(pack.constraints.get("retention_ttl_days"), int)
        else 90,
        reviewer_note_visibility="staff_only",
        status="draft",
        review_note=(
            "Authored-manifest source-pack scaffold awaiting curate-sync and "
            "review by a named curator."
            if authored
            else "Generated WS6 source-pack draft awaiting review by a named curator."
        ),
        approved_by=None,
        approved_at=None,
        created_at=now,
        updated_at=now,
    )


def build_intake_case(
    pack: BusinessContextPack,
    *,
    source_pack_id: UUID,
) -> CaseSpec:
    # Candidate surfaces render this title as data and must never say
    # "sample" (owner rule); the pack name is the authored title verbatim.
    title = pack.name
    scenario = (
        f"{pack.core_task_description.strip()} "
        "Use only the provided synthetic materials and record uncertainty before recommending action."
    ).strip()
    tools = _tool_ids(pack)
    return CaseSpec(
        tenant_id=pack.tenant_id,
        context_pack_id=pack.id,
        source_pack_id=source_pack_id,
        title=title,
        scenario=scenario,
        artifacts=_candidate_artifacts(pack),
        metrics=[],
        allowed_tools=tools,
        simulator_block_ids=[_intake_primary_block_id(pack)],
        simulator_tool_ids=tools,
    )


def submit_intake_draft_task_family(
    *,
    pack: BusinessContextPack,
    user: UserContext,
    payload: IntakeDraftTaskFamilyRequest,
    idempotency_key: str,
) -> JobAccepted:
    flow_config = payload.flow_config or NewTaskFamilyFlowConfig()
    if flow_config.material_formats is None:
        # A new family stores its materials in the HTML formats unless the request opts out (H34).
        flow_config = flow_config.model_copy(update={"material_formats": NEW_FAMILY_MATERIAL_FORMATS})
    source_pack_origin = (
        AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN
        if payload.generation_mode == "authored"
        else GENERATED_SOURCE_PACK_ORIGIN
    )
    source_pack = _build_source_pack(
        pack,
        user,
        pack_variant=flow_config.attempts[0].pack_variant,
        source_pack_origin=source_pack_origin,
    )
    case = validate_case_blueprint(
        build_intake_case(pack, source_pack_id=source_pack.id)
    )
    source_pack_repository.save_pack(source_pack)
    if payload.generation_mode == "authored":
        require_authored_source_pack_for_generation(
            case,
            user.tenant_id,
            source_pack.id,
        )
    else:
        require_source_pack_for_generation(
            case,
            user.tenant_id,
            source_pack.id,
        )
    case_repository.save_case(case)

    request_payload = {
        "case_id": str(case.id),
        "source_pack_id": str(source_pack.id),
        "mode": "live",
        "template_id": None,
        "variant_count": payload.variant_count,
        "model_override": payload.model_override,
        "reasoning_effort": payload.reasoning_effort,
        "thinking_budget_tokens": payload.thinking_budget_tokens,
        "context_pack_id": str(pack.id),
        "source_pack_origin": source_pack_origin,
        "material_synthesis_context": _material_synthesis_context(pack),
        "flow_config": flow_config.model_dump(mode="json"),
    }
    if payload.generation_mode == "authored":
        for model_key in (
            "model_override",
            "reasoning_effort",
            "thinking_budget_tokens",
            "material_synthesis_context",
        ):
            request_payload.pop(model_key)
        request_payload.update(
            {
                "generation_mode": "authored",
                "authored_content": payload.authored_content,
            }
        )
    return submit_job(
        job_type="generate",
        target_type="case",
        target_id=case.id,
        user=user,
        request_payload=request_payload,
        idempotency_key=idempotency_key,
    )
