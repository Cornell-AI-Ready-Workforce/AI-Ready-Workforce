"""Generated source-pack approval, publication, and workspace seeding.

Generated packs start as drafts. Publication checks the live pack for named
human approval and rejects placeholders even after approval. An already
published family can still serve sessions with a system-approved pack.
Generic seeding uses generated packs after approval, raises for draft
generated packs, and skips hand-authored spec packs.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from family_unit import attach_unit
from helpers import valid_publish_payload

from app.schemas.cases import CaseSpec
from app.schemas.source_packs import SourcePack, SourcePackMaterial
from app.schemas.task_families import TaskFamily
from app.services.jobs import process_jobs_until_empty
from app.repositories.runtime import case_repository, source_pack_repository
from app.services.source_pack_workspace import (
    SourcePackWorkspaceSeedError,
    SourcePackWorkspaceSeedPlan,
    generated_source_pack_workspace_seed_plan,
)
from bound_family import publish_bound

# The origin marker identifies generated families after a human approves the pack.
SEED_ORIGIN_KEY = "source_pack_origin"
SEED_ORIGIN_VALUE = "generator_intake"
SYSTEM_GENERATOR = "system:generator"

WS6_GENERATED_OWNER = "AI-Ready Workforce WS6 generator"
WS6_GENERATED_VERSION = "ws6-intake-draft-v1"


# HTTP-flow helpers
def _intake_payload() -> dict:
    return {
        "name": "Customer Operations Escalation Manager",
        "role_focus": "customer_operations_manager",
        "role_context": {
            "onet_soc_code": "11-1021.00",
            "role_level": "frontline manager",
            "business_unit": "Customer Operations",
            "tools": ["dashboard_workspace", "copilot"],
        },
        "job_description": (
            "Managers review risky support queues, reconcile policy constraints, "
            "and write escalation-ready recommendations for senior operations leads."
        ),
        "core_task_description": (
            "The manager prioritizes reviewing a queue snapshot, identifies "
            "which customer issues need escalation, checks policy exceptions, and "
            "drafts a concise action memo with AI support where it adds leverage."
        ),
        "materials_hints": [
            {
                "name": "queue_snapshot.csv",
                "hint": (
                    "queue_snapshot.csv with priority, account tier, wait time, "
                    "and policy flag columns"
                ),
            },
            {
                "name": "refund_policy.md",
                "hint": "refund_policy.md with allowed exception language",
            },
            {
                "name": "manager_memo_template.md",
                "hint": "manager_memo_template.md for the final escalation note",
            },
        ],
        "examples": ["Prioritize refund escalations after a support backlog spike."],
        "constraints": {
            "timebox_minutes": 45,
            "synthetic_only": True,
            "primary_block_id": "policy_judgment",
        },
    }


def _job_result(client, job_id, headers) -> dict:
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _intake_to_generated_family(client, admin_headers, *, idempotency_key: str) -> dict:
    """Run intake -> draft-task-family and return the generated task-family payload."""
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": idempotency_key},
        json={"variant_count": 5},
    )
    assert accepted.status_code == 202
    return _job_result(client, accepted.json()["job_id"], admin_headers)["task_family"]


def _intake_review_to_approved(client, admin_headers, reviewer_headers, *, idempotency_key: str) -> tuple[str, str]:
    """intake -> draft -> named-reviewer approve. No source-pack curation.

    Returns ``(task_family_id, source_pack_id)`` for genuine, persisted rows.
    """
    task_family = _intake_to_generated_family(client, admin_headers, idempotency_key=idempotency_key)
    task_family_id = task_family["id"]
    source_pack_id = task_family["generation_diagnostics"]["source_pack_id"]
    reviewed = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "Named curator approved the generated draft."},
    )
    assert reviewed.status_code == 200
    return task_family_id, source_pack_id


def _curate_generated_source_pack(client, admin_headers, source_pack_id: str) -> None:
    """Human curator replaces placeholder materials then approves (approved_by=admin_1)."""
    fetched = client.get(f"/v1/source-packs/{source_pack_id}", headers=admin_headers)
    assert fetched.status_code == 200
    materials = []
    for material in fetched.json()["materials"]:
        metadata = dict(material.get("metadata") or {})
        if metadata.pop("is_placeholder", None) is True:
            material = {
                **material,
                "content": f"Curated grounding material for {material['title']}.",
                "metadata": metadata,
            }
        materials.append(material)
    updated = client.patch(
        f"/v1/source-packs/{source_pack_id}",
        headers=admin_headers,
        json={"materials": materials},
    )
    assert updated.status_code == 200
    approved = client.post(
        f"/v1/source-packs/{source_pack_id}/approve",
        headers=admin_headers,
        json={"review_note": "Human curator replaced generated placeholders."},
    )
    assert approved.status_code == 200
    assert approved.json()["approved_by"] == "admin_1"


def _force_pack(
    source_pack_id: str,
    *,
    status: str,
    approved_by: str | None,
    strip_placeholders: bool,
    strip_origin: bool = False,
) -> SourcePack:
    pack = source_pack_repository.get_pack(UUID(source_pack_id))
    assert pack is not None
    materials = []
    for material in pack.materials:
        metadata = dict(material.metadata)
        if strip_placeholders:
            metadata.pop("is_placeholder", None)
        materials.append(material.model_copy(update={"metadata": metadata}))
    permissions = dict(pack.permissions)
    if strip_origin:
        permissions.pop(SEED_ORIGIN_KEY, None)
    updated = pack.model_copy(
        update={
            "status": status,
            "approved_by": approved_by,
            "approved_at": datetime.now(timezone.utc) if approved_by else None,
            "materials": materials,
            "permissions": permissions,
            "updated_at": datetime.now(timezone.utc),
        }
    )
    source_pack_repository.save_pack(updated)
    return updated


def _merge_diagnostics(task_family_id: str, updates: dict) -> TaskFamily:
    task_family = case_repository.get_task_family(UUID(task_family_id))
    assert task_family is not None
    merged = {**(task_family.generation_diagnostics or {}), **updates}
    updated = task_family.model_copy(update={"generation_diagnostics": merged})
    case_repository.save_task_family(updated)
    return updated


def _set_marker_absent_legacy_diagnostics(task_family_id: str) -> TaskFamily:
    task_family = case_repository.get_task_family(UUID(task_family_id))
    assert task_family is not None
    diagnostics = dict(task_family.generation_diagnostics or {})
    diagnostics.pop(SEED_ORIGIN_KEY, None)
    diagnostics.update(
        {
            "source_pack_approved_by": SYSTEM_GENERATOR,
            "source_pack_approved_at": datetime.now(timezone.utc).isoformat(),
            "source_pack_status": "approved",
        }
    )
    updated = task_family.model_copy(update={"generation_diagnostics": diagnostics})
    case_repository.save_task_family(updated)
    persisted = case_repository.get_task_family(updated.id)
    assert persisted is not None
    assert SEED_ORIGIN_KEY not in persisted.generation_diagnostics
    return persisted


# --------------------------------------------------------------------------- #
# Unit-level seed-plan fixtures (constructed directly; no HTTP flow).
# --------------------------------------------------------------------------- #
def _save_generated_case_and_pack(
    *,
    tenant_id: str,
    pack_status: str,
    approved_by: str | None,
    owner: str = WS6_GENERATED_OWNER,
    version: str = WS6_GENERATED_VERSION,
) -> tuple[CaseSpec, SourcePack]:
    material = SourcePackMaterial(
        id="stakeholder_brief",
        title="Employer intake brief",
        content="Role focus: escalation triage. Candidate-visible grounding material.",
        metadata={"candidate_visible": True, "source": "ws6_intake"},
    )
    pack = SourcePack(
        tenant_id=tenant_id,
        title="generated source pack",
        source_type="mock_assessment_data",
        materials=[material],
        permissions={
            "allowed_for_generation": True,
            "synthetic_only": True,
            "source_pack_owner": owner,
            "source_pack_version": version,
        },
        retention_ttl_days=90,
        status=pack_status,
        approved_by=approved_by,
        approved_at=datetime.now(timezone.utc) if approved_by else None,
    )
    source_pack_repository.save_pack(pack)
    case = CaseSpec(
        tenant_id=tenant_id,
        source_pack_id=pack.id,
        title="Generated core-task work sample",
        scenario="Review the queue snapshot and draft an escalation memo.",
    )
    case_repository.save_case(case)
    return case, pack


def _task_family_for(case: CaseSpec, *, diagnostics: dict) -> TaskFamily:
    return TaskFamily(case_id=case.id, rubric_id=uuid4(), generation_diagnostics=diagnostics)


def test_generated_source_pack_persists_as_draft_not_system_approved(client, admin_headers):
    task_family = _intake_to_generated_family(client, admin_headers, idempotency_key="c2-draft-persist")
    source_pack_id = task_family["generation_diagnostics"]["source_pack_id"]

    pack = client.get(f"/v1/source-packs/{source_pack_id}", headers=admin_headers)
    assert pack.status_code == 200
    body = pack.json()
    assert body["status"] == "draft"
    assert body["approved_by"] != SYSTEM_GENERATOR
    assert body["approved_by"] is None
    # Provenance snapshot must not record a system:generator approval either.
    assert task_family["generation_diagnostics"].get("source_pack_approved_by") != SYSTEM_GENERATOR


def test_generated_family_stamps_origin_seed_marker(client, admin_headers):
    task_family = _intake_to_generated_family(client, admin_headers, idempotency_key="c2-origin-marker")
    diagnostics = task_family["generation_diagnostics"]
    assert diagnostics.get(SEED_ORIGIN_KEY) == SEED_ORIGIN_VALUE


def test_system_approved_nonplaceholder_pack_blocked_from_publish(client, admin_headers, reviewer_headers):
    task_family_id, source_pack_id = _intake_review_to_approved(
        client, admin_headers, reviewer_headers, idempotency_key="c2-system-approved-block"
    )
    # Remove placeholders to isolate the named-approver check.
    _force_pack(source_pack_id, status="approved", approved_by=SYSTEM_GENERATOR, strip_placeholders=True)
    _merge_diagnostics(
        task_family_id,
        {
            SEED_ORIGIN_KEY: SEED_ORIGIN_VALUE,
            "source_pack_approved_by": SYSTEM_GENERATOR,
            "source_pack_status": "approved",
        },
    )

    resp = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert resp.status_code == 409
    detail = resp.json()["detail"].lower()
    assert ("named human" in detail) or (SYSTEM_GENERATOR in detail)


def test_marker_absent_legacy_system_approved_pack_blocked_from_publish(
    client, admin_headers, reviewer_headers
):
    task_family_id, source_pack_id = _intake_review_to_approved(
        client,
        admin_headers,
        reviewer_headers,
        idempotency_key="c2-legacy-system-approved-block",
    )
    _force_pack(
        source_pack_id,
        status="approved",
        approved_by=SYSTEM_GENERATOR,
        strip_placeholders=True,
        strip_origin=True,
    )
    _set_marker_absent_legacy_diagnostics(task_family_id)

    response = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )

    assert response.status_code == 409
    detail = response.json()["detail"].lower()
    assert ("named human" in detail) or (SYSTEM_GENERATOR in detail)


def test_seed_plan_seeds_human_approved_generated_pack(client):
    case, pack = _save_generated_case_and_pack(
        tenant_id="tenant_a", pack_status="approved", approved_by="curator_admin_1"
    )
    # The origin marker is enough to select the generated-pack seed path.
    task_family = _task_family_for(case, diagnostics={SEED_ORIGIN_KEY: SEED_ORIGIN_VALUE})

    plan = generated_source_pack_workspace_seed_plan(task_family, tenant_id="tenant_a")
    assert isinstance(plan, SourcePackWorkspaceSeedPlan)
    assert plan.pack.id == pack.id
    assert len(plan.materials) == 1


def test_seed_plan_unapproved_generated_pack_raises(client):
    case, _pack = _save_generated_case_and_pack(
        tenant_id="tenant_a", pack_status="draft", approved_by=None
    )
    task_family = _task_family_for(case, diagnostics={SEED_ORIGIN_KEY: SEED_ORIGIN_VALUE})

    with pytest.raises(SourcePackWorkspaceSeedError):
        generated_source_pack_workspace_seed_plan(task_family, tenant_id="tenant_a")


def test_named_human_approval_publishes_generated_family(client, admin_headers, reviewer_headers):
    task_family_id, source_pack_id = _intake_review_to_approved(
        client, admin_headers, reviewer_headers, idempotency_key="c2-human-approve-publish"
    )
    _curate_generated_source_pack(client, admin_headers, source_pack_id)

    published = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert published.status_code == 200
    assert published.json()["status"] == "published"

    pack = client.get(f"/v1/source-packs/{source_pack_id}", headers=admin_headers).json()
    assert pack["status"] == "approved"
    assert pack["approved_by"] == "admin_1"  # named human via approve_source_pack


def test_synthesis_did_not_complete_placeholder_material_still_blocks_publish_even_with_human_approval(
    client, admin_headers, reviewer_headers
):
    task_family_id, source_pack_id = _intake_review_to_approved(
        client, admin_headers, reviewer_headers, idempotency_key="c2-placeholder-still-blocks"
    )
    # Successful worker synthesis emits real materials. Narrowly model a persisted
    # incomplete-synthesis state so this test continues to pin the publish gate.
    fetched = client.get(f"/v1/source-packs/{source_pack_id}", headers=admin_headers)
    assert fetched.status_code == 200
    materials = fetched.json()["materials"]
    assert materials
    assert all((material.get("metadata") or {}).get("is_placeholder") is not True for material in materials)
    materials[0] = {
        **materials[0],
        "metadata": {**(materials[0].get("metadata") or {}), "is_placeholder": True},
    }
    updated = client.patch(
        f"/v1/source-packs/{source_pack_id}",
        headers=admin_headers,
        json={"materials": materials},
    )
    assert updated.status_code == 200

    # Human approval does not erase the synthesis-failure signal.
    approved = client.post(
        f"/v1/source-packs/{source_pack_id}/approve",
        headers=admin_headers,
        json={"review_note": "Human approved although synthesis did not complete."},
    )
    assert approved.status_code == 200
    assert approved.json()["approved_by"] == "admin_1"
    # Mark the family as generated so publication checks the live pack.
    _merge_diagnostics(task_family_id, {SEED_ORIGIN_KEY: SEED_ORIGIN_VALUE})

    blocked = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert blocked.status_code == 409
    assert "placeholder" in blocked.json()["detail"].lower()


def test_seed_plan_skips_hand_authored_spec_pack(client):
    case, _pack = _save_generated_case_and_pack(
        tenant_id="tenant_a",
        pack_status="approved",
        approved_by="pro_intake_curator",
        owner="PRO Intake hand-authored spec pack",
        version="pro-intake-v1",
    )
    task_family = _task_family_for(
        case,
        diagnostics={
            "mode": "hand_authored_spec_pack",
            "generation_mode": "hand_authored",
            "source_pack_approved_by": "pro_intake_curator",
        },
    )

    assert generated_source_pack_workspace_seed_plan(task_family, tenant_id="tenant_a") is None


def test_repository_does_not_enrich_arbitrary_source_pack_origin(client):
    case, pack = _save_generated_case_and_pack(
        tenant_id="tenant_a",
        pack_status="approved",
        approved_by="partner_scan_curator",
        owner="Partner Scan hand-authored spec pack",
        version="partner-scan-v1",
    )
    source_pack_repository.save_pack(
        pack.model_copy(
            update={
                "permissions": {
                    **pack.permissions,
                    SEED_ORIGIN_KEY: "partner_scan",
                }
            }
        )
    )
    task_family = _task_family_for(
        case,
        diagnostics={
            "source_pack_id": str(pack.id),
            "source_pack_approved_by": "partner_scan_curator",
        },
    )

    case_repository.save_task_family(task_family)

    persisted = case_repository.get_task_family(task_family.id)
    assert persisted is not None
    assert SEED_ORIGIN_KEY not in persisted.generation_diagnostics


def test_grandfathered_published_generated_family_reads_and_creates_session(
    client, admin_headers, reviewer_headers, candidate_headers
):
    """Apply the approval gate at publication so existing published families can still serve sessions."""
    task_family_id, source_pack_id = _intake_review_to_approved(
        client, admin_headers, reviewer_headers, idempotency_key="c2-grandfathered"
    )
    # Grandfathered live pack: system-approved, non-placeholder.
    legacy_pack = _force_pack(
        source_pack_id,
        status="approved",
        approved_by=SYSTEM_GENERATOR,
        strip_placeholders=True,
        strip_origin=True,
    )
    # Save as published directly to model a family that predates the approval gate.
    task_family = _set_marker_absent_legacy_diagnostics(task_family_id)
    case_repository.save_task_family(
        task_family.model_copy(update={"status": "published", "template_lifecycle_status": "active"}))
    attach_unit(task_family_id, roles=False)  # a session needs a unit

    read = client.get(f"/v1/task-families/{task_family_id}", headers=admin_headers)
    assert read.status_code == 200
    assert read.json()["status"] == "published"

    session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False, "workspace_runtime": "candidate_workspace"},
        },
    )
    assert session.status_code == 201

    artifacts = client.get(
        f"/v1/sessions/{session.json()['id']}/workspace/artifacts",
        headers=candidate_headers,
    )
    assert artifacts.status_code == 200
    items = artifacts.json()["items"]
    expected_material_ids = {
        material.id
        for material in legacy_pack.materials
        if material.metadata.get("candidate_visible") is True
    }
    assert len(expected_material_ids) == 5
    assert len(items) == len(expected_material_ids)
    assert {
        item["latest_revision"]["metadata"]["material_id"] for item in items
    } == expected_material_ids


def test_generation_quality_grounding_check_exempts_authored_manifests() -> None:
    """Authored briefs deliberately don't enumerate their workspace files, so
    the generated-variant grounding heuristic misfires on them (the pilot
    package scored 0.455 against the 0.80 floor and publish was blocked;
    owner pick 2026-08-23: exempt authored origin — generator drift cannot
    occur when a human authored both prompt and files, and the named-human
    validity review covers content quality). Generated families keep the
    check, and the diversity/leakage checks apply to both."""
    from app.services.family_publication import _generation_quality_failures

    diagnostics = {
        "diversity_passed": True,
        "rubric_leakage_detected": False,
        "grounding_coverage_score": 0.455,
    }
    assert any(
        "grounding coverage" in failure
        for failure in _generation_quality_failures(dict(diagnostics))
    )
    authored = dict(diagnostics, source_pack_origin="authored_manifest")
    assert _generation_quality_failures(authored) == []
    authored_leaky = dict(authored, rubric_leakage_detected=True)
    assert _generation_quality_failures(authored_leaky) == ["rubric leakage"]
