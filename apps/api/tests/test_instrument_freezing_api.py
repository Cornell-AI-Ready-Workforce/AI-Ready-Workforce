from __future__ import annotations

from uuid import uuid4

from helpers import valid_publish_payload

from app.schemas.cases import (
    CaseSpec,
    Rubric,
    RubricDimension,
    TaskVariant,
)
from app.schemas.source_packs import (
    SourcePack,
    SourcePackMaterial,
)
from app.schemas.task_families import (
    TaskFamily,
)
from app.repositories.runtime import case_repository, source_pack_repository
from app.repositories.runtime import session_repository
from app.services.source_packs import GENERATED_SOURCE_PACK_ORIGIN
from bound_family import bound_flow_config, publish_bound
from family_unit import attach_unit


def _source_pack(
    *,
    tenant_id: str,
    pack_variant: str,
    material_id: str,
    path: str,
    content: str,
) -> SourcePack:
    pack = SourcePack(
        tenant_id=tenant_id,
        title=f"{pack_variant} source pack",
        source_type="mock_assessment_data",
        materials=[
            SourcePackMaterial(
                id=material_id,
                title=path,
                content=content,
                metadata={
                    "candidate_visible": True,
                    "path": path,
                    "artifact_type": "md",
                },
            )
        ],
        permissions={
            "allowed_for_generation": True,
            "synthetic_only": True,
            "source_pack_variant": pack_variant,
        },
        retention_ttl_days=90,
        status="approved",
        approved_by="curator_1",
    )
    source_pack_repository.save_pack(pack)
    return pack


def _rubric(tenant_id: str) -> Rubric:
    rubric = Rubric(
        dimensions=[
            RubricDimension(
                key="deliver",
                anchor="Produces a clear, evidence-grounded deliverable.",
                weight=1.0,
                score_bands={
                    "1": "The deliverable is unsupported.",
                    "3": "The deliverable is partially supported.",
                    "5": "The deliverable is fully supported.",
                },
            )
        ],
        version="1.0",
    )
    case_repository.save_rubric(rubric, owner_tenant_id=tenant_id)
    return rubric


def _two_attempt_family(
    *,
    tenant_id: str = "tenant_a",
    status: str,
    missing_attempt_2_pack: bool = False,
    generated_origin: bool = False,
) -> tuple[TaskFamily, SourcePack, SourcePack | None]:
    attempt_1_pack = _source_pack(
        tenant_id=tenant_id,
        pack_variant="attempt_1",
        material_id="attempt_1_brief",
        path="attempt_1.md",
        content="Frozen Attempt 1 material.",
    )
    attempt_2_pack = (
        None
        if missing_attempt_2_pack
        else _source_pack(
            tenant_id=tenant_id,
            pack_variant="attempt_2_sibling",
            material_id="attempt_2_brief",
            path="attempt_2.md",
            content="Frozen Attempt 2 material.",
        )
    )
    case = CaseSpec(
        tenant_id=tenant_id,
        # The publish-conflict test deliberately leaves the case-level pack
        # unset: each attempt declares its pack, so the publish validator must
        # inspect flow_config rather than being pre-empted by legacy provenance.
        source_pack_id=attempt_1_pack.id if attempt_2_pack is not None else None,
        title="Two-attempt frozen Workspace task",
        scenario="Use the supplied attempt-specific material to write a memo.",
        artifacts=[],
        metrics=[],
        allowed_tools=["copilot"],
        status="published",
        version="1.0",
    )
    case_repository.save_case(case)

    rubric = _rubric(tenant_id)
    attempt_1_variant = TaskVariant(
        prompt="Complete Attempt 1.",
        deliverables=["memo"],
    )
    attempt_2_variant = TaskVariant(
        prompt="Complete Attempt 2 using the near-transfer material.",
        deliverables=["memo"],
    )
    attempt_2_pack_id = (
        attempt_2_pack.id if attempt_2_pack is not None else uuid4()
    )
    family = TaskFamily(
        case_id=case.id,
        variants=[attempt_1_variant, attempt_2_variant],
        rubric_id=rubric.id,
        status=status,
        version=1,
        generation_diagnostics={
            "diversity_passed": True,
            "rubric_leakage_detected": False,
            "grounding_coverage_score": 1.0,
            **(
                {"source_pack_origin": GENERATED_SOURCE_PACK_ORIGIN}
                if generated_origin
                else {}
            ),
        },
        # A retired protocol cannot launch (L541), so the family is on steps_v1.
        flow_config=bound_flow_config({
            "attempt_mode": "two_attempt",
            "allow_single_attempt": True,
            "attempts": [
                {
                    "key": "attempt_1",
                    "task_variant_id": str(attempt_1_variant.id),
                    "pack_variant": "attempt_1",
                    "source_pack_id": str(attempt_1_pack.id),
                    "rubric_behavior": "baseline",
                    "rubric_id": str(rubric.id),
                },
                {
                    "key": "attempt_2",
                    "task_variant_id": str(attempt_2_variant.id),
                    "pack_variant": "attempt_2_sibling",
                    "source_pack_id": str(attempt_2_pack_id),
                    "rubric_behavior": "baseline",
                    "rubric_id": str(rubric.id),
                },
            ],
        }),
        data_pack_contract_version="1.0",
    )
    case_repository.save_task_family(family)
    return family, attempt_1_pack, attempt_2_pack


def test_publish_rejects_flow_config_with_missing_attempt_2_pack(
    client,
    reviewer_headers,
) -> None:
    family, _, _ = _two_attempt_family(
        status="approved",
        missing_attempt_2_pack=True,
    )

    response = publish_bound(
        client, family.id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )

    assert response.status_code == 409
    assert (
        response.json()["detail"]
        == "flow_config_required_source_pack_not_found:attempt_2"
    )


def test_publish_rejects_deliverable_material_without_label(
    client,
    reviewer_headers,
) -> None:
    family, attempt_1_pack, _ = _two_attempt_family(status="approved")
    material = attempt_1_pack.materials[0]
    material.metadata["deliverable"] = "memo"
    material.metadata["ai_draft"] = True
    source_pack_repository.save_pack(attempt_1_pack)

    response = publish_bound(
        client, family.id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )

    assert response.status_code == 409
    assert (
        response.json()["detail"]
        == "source_pack_deliverable_label_required:attempt_1:attempt_1_brief"
    )


def test_publish_rejects_deliverable_material_without_ai_draft(
    client,
    reviewer_headers,
) -> None:
    family, attempt_1_pack, _ = _two_attempt_family(status="approved")
    material = attempt_1_pack.materials[0]
    material.metadata.update(
        {
            "deliverable": "memo",
            "deliverable_label": "Decision memo",
        }
    )
    source_pack_repository.save_pack(attempt_1_pack)

    response = publish_bound(
        client, family.id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "source_pack_deliverable_ai_draft_required:"
        "attempt_1:attempt_1_brief"
    )


def test_publish_accepts_deliverable_material_with_ai_draft(
    client,
    reviewer_headers,
) -> None:
    family, attempt_1_pack, _ = _two_attempt_family(status="approved")
    material = attempt_1_pack.materials[0]
    material.metadata.update(
        {
            "deliverable": "memo",
            "deliverable_label": "Decision memo",
            "ai_draft": True,
        }
    )
    source_pack_repository.save_pack(attempt_1_pack)
    family = family.model_copy(
        update={
            "generation_diagnostics": {
                **family.generation_diagnostics,
                "source_pack_id": str(attempt_1_pack.id),
                "source_pack_owner": "test_curator",
                "source_pack_version": "1.0",
                "source_pack_status": "approved",
                "source_pack_material_count": len(attempt_1_pack.materials),
                "source_pack_approved_by": "curator_1",
                "source_pack_approved_at": "2026-07-27T00:00:00Z",
                "assessment_format": "role_work_sample",
                "review_decision": "approve",
                "reviewed_by": "reviewer_1",
                "reviewed_at": "2026-07-27T00:00:00Z",
            }
        }
    )
    case_repository.save_task_family(family)

    response = publish_bound(
        client, family.id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "published"


def test_session_creation_resolves_full_instrument_before_atomic_insert(
    client,
    reviewer_headers,
) -> None:
    family, _, _ = _two_attempt_family(
        status="published",
        missing_attempt_2_pack=True,
    )
    before = {
        session.id
        for session in session_repository.list_sessions("tenant_a")
    }

    response = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": str(family.id),
            "candidate_id": "candidate_atomic",
            "attempt_key": "attempt_2",
            "policy": {"raw_content_opt_in": False},
        },
    )

    assert response.status_code == 409
    assert (
        response.json()["detail"]
        == "flow_config_required_source_pack_not_found:attempt_2"
    )
    assert {
        session.id
        for session in session_repository.list_sessions("tenant_a")
    } == before


def test_attempt_2_workspace_serves_frozen_material_after_pack_edit(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    family, _, attempt_2_pack = _two_attempt_family(
        status="published",
        generated_origin=True,
    )
    assert attempt_2_pack is not None
    attach_unit(family.id, roles=False)

    created = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": str(family.id),
            "candidate_id": "candidate_1",
            "attempt_key": "attempt_2",
            "policy": {
                "raw_content_opt_in": False,
                "workspace_runtime": "candidate_workspace",
            },
        },
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]

    edited_pack = attempt_2_pack.model_copy(
        update={
            "materials": [
                attempt_2_pack.materials[0].model_copy(
                    update={"content": "Edited after session creation."}
                )
            ]
        }
    )
    source_pack_repository.save_pack(edited_pack)
    stored_edit = source_pack_repository.get_pack(attempt_2_pack.id)
    assert stored_edit is not None
    assert stored_edit.materials[0].content == "Edited after session creation."

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/artifacts",
        headers=candidate_headers,
    )

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["title"] == "attempt_2.md"
    assert (
        items[0]["latest_revision"]["content"]
        == "Frozen Attempt 2 material."
    )
    assert items[0]["latest_revision"]["metadata"]["source_pack_id"] == str(
        attempt_2_pack.id
    )
    assert (
        items[0]["latest_revision"]["metadata"]["material_id"]
        == "attempt_2_brief"
    )
