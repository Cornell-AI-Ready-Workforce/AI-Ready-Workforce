"""The published Candidate Workspace families of the launch tests, on the live steps_v1 protocol.

Launch and staff session creation refuse a family on a retired protocol (L541), so these families are steps_v1.
Each one carries the scoring unit of its own materials (family_unit.attach_unit), as every launched family must.
It lives apart from helpers.py, which may not grow (check_file_size.py).
"""

from bound_family import STUDY1_BINDING
from family_unit import attach_unit


def create_candidate_workspace_family(*, tenant_id="tenant_a"):
    """Create a published family with candidate and reviewer-only pack material."""
    from app.schemas.cases import (
        CaseSpec,
        Rubric,
        RubricDimension,
        TaskVariant,
    )
    from app.schemas.source_packs import (
        SourcePackMaterial,
    )
    from app.schemas.score_protocols import ScoringBinding
    from app.schemas.task_families import (
        TaskFamily,
        TaskFamilyFlowConfig,
    )
    from app.repositories.runtime import case_repository, source_pack_repository
    from app.services.source_packs import persist_single_attempt_instrument_pack

    case = CaseSpec(
        tenant_id=tenant_id,
        title="Operations evidence review",
        scenario="Review the evidence and prepare two decision artifacts.",
        artifacts=[],
        metrics=[],
        allowed_tools=["copilot"],
        simulator_block_ids=["analysis_core"],
        simulator_tool_ids=["copilot"],
        status="published",
        version="v1",
    )
    rubric = Rubric(
        dimensions=[
            RubricDimension(
                key="deliver",
                anchor="Produces useful decision artifacts.",
                weight=1.0,
                score_bands={"1": "weak", "3": "adequate", "5": "strong"},
            )
        ],
        version="v1",
    )
    variant = TaskVariant(
        prompt="Review the source evidence and prepare the action plan and stakeholder note.",
        deliverables=["action_plan", "stakeholder_note"],
    )
    family = TaskFamily(
        case_id=case.id,
        variants=[variant],
        rubric_id=rubric.id,
        status="published",
        version=1,
        flow_config=TaskFamilyFlowConfig(scoring_protocol="steps_v1", scoring_binding=ScoringBinding(**STUDY1_BINDING)),
    )
    family, pack = persist_single_attempt_instrument_pack(
        task_family=family,
        tenant_id=tenant_id,
        title=case.title,
        approved_by="test_curator",
    )
    pack = pack.model_copy(
        update={
            "materials": [
                SourcePackMaterial(
                    id="source_evidence",
                    title="source_evidence.md",
                    content="Candidate-visible source evidence.",
                    metadata={
                        "candidate_visible": True,
                        "path": "source_evidence.md",
                        "artifact_type": "md",
                    },
                ),
                SourcePackMaterial(
                    id="action_plan",
                    title="action_plan.json",
                    content="{}",
                    metadata={
                        "candidate_visible": True,
                        "path": "action_plan.json",
                        "artifact_type": "json",
                        "deliverable": "action_plan",
                        "deliverable_label": "Action plan",
                        "ai_draft": True,
                    },
                ),
                SourcePackMaterial(
                    id="stakeholder_note",
                    title="stakeholder_note.md",
                    content="Draft stakeholder note.",
                    metadata={
                        "candidate_visible": True,
                        "path": "stakeholder_note.md",
                        "artifact_type": "md",
                        "deliverable": "stakeholder_note",
                        "deliverable_label": "Stakeholder note",
                        "ai_draft": True,
                    },
                ),
                SourcePackMaterial(
                    id="reviewer_key",
                    title="reviewer/key.json",
                    content='{"hidden": true}',
                    metadata={
                        "candidate_visible": False,
                        "path": "reviewer/key.json",
                        "artifact_type": "json",
                    },
                ),
            ]
        }
    )
    case = case.model_copy(update={"source_pack_id": pack.id})
    source_pack_repository.save_pack(pack)
    case_repository.save_case(case)
    case_repository.save_rubric(rubric, owner_tenant_id=tenant_id)
    case_repository.save_task_family(family)
    attach_unit(family.id, roles=False)
    return case_repository.get_task_family(family.id)


def create_two_attempt_candidate_workspace_family(*, tenant_id="tenant_a"):
    """Create a published Candidate Workspace family with a near-transfer task."""
    from uuid import UUID, uuid4

    from app.repositories.runtime import (
        case_repository,
        source_pack_repository,
    )

    family = create_candidate_workspace_family(tenant_id=tenant_id)
    baseline_attempt = family.flow_config.attempts[0]
    baseline_pack = source_pack_repository.get_pack(
        UUID(str(baseline_attempt.source_pack_id))
    )
    assert baseline_pack is not None
    next_pack = baseline_pack.model_copy(
        deep=True,
        update={
            "id": uuid4(),
            "title": "Near-transfer candidate workspace pack",
            "materials": [
                material.model_copy(
                    update={"content": f"Near-transfer: {material.content}"}
                )
                for material in baseline_pack.materials
            ],
            "permissions": {
                **baseline_pack.permissions,
                "source_pack_variant": "near_transfer",
            },
        },
    )
    source_pack_repository.save_pack(next_pack)
    next_variant = family.variants[0].model_copy(
        deep=True,
        update={
            "id": uuid4(),
            "prompt": "Revise the decision artifacts using the near-transfer evidence.",
            "difficulty_level": "attempt_2",
        },
    )
    next_attempt = baseline_attempt.model_copy(
        update={
            "key": "attempt_2",
            "task_variant_id": next_variant.id,
            "pack_variant": "near_transfer",
            "source_pack_id": next_pack.id,
        },
    )
    family = family.model_copy(
        update={
            "variants": [family.variants[0], next_variant],
            "flow_config": family.flow_config.model_copy(
                update={
                    "attempt_mode": "two_attempt",
                    "allow_single_attempt": True,
                    "attempts": [baseline_attempt, next_attempt],
                }
            ),
        }
    )
    case_repository.save_task_family(family)
    # Task 2 needs a unit with a second facts sheet.
    attach_unit(family.id, roles=False)
    return case_repository.get_task_family(family.id)
