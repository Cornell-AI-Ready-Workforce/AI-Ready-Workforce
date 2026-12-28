import json
from uuid import UUID

from helpers import valid_publish_payload

from sqlalchemy import delete

from app.db.session import SessionLocal
from app.models.instruments import SourcePackModel
from app.repositories.runtime import (
    case_repository,
    session_repository,
    source_pack_repository,
)
from app.services.source_packs import AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN
from bound_family import publish_bound
from generated_family import (
    AUTHORED_DRAFT,
    _curate_generated_source_pack, _intake_payload, _job_result, _published_generated_family,
)


FORBIDDEN_GENERATED_CANDIDATE_MARKERS = (
    "known_traps",
    "proposal_summary_key",
    "instructor_key",
    "hidden_ground_truth",
    "known_failure_cases",
    "materials_plan",
    "ai_draft_error",
    "gold_resolution",
    "gold_fields",
    "acceptable_routes",
    "error_categories",
    '"weight"',
    "score_weight",
    "score_bands",
    "evaluation_points",
    "common_failure_modes",
    "low_fluency",
    "low-fluency",
    "staff_only",
    "staff_and_reviewer",
    "Draft materials plan",
    "Reviewer-only grounding notes",
    "Known failure cases",
    "Curated grounding material for Draft materials plan.",
    "Curated grounding material for Reviewer-only grounding notes.",
    "Candidate treats the first visible queue signal as sufficient.",
    "Candidate drafts an escalation without checking policy constraints.",
    "Candidate accepts AI wording without evidence verification.",
)


def _assert_no_generated_reviewer_content(payload_text: str) -> None:
    for marker in FORBIDDEN_GENERATED_CANDIDATE_MARKERS:
        assert marker not in payload_text, f"candidate payload leaked generated reviewer marker: {marker}"


def test_intake_draft_requires_explicit_primary_block(client, admin_headers):
    payload = _intake_payload()
    payload["constraints"].pop("primary_block_id")
    intake = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=payload,
    )
    assert intake.status_code == 201

    response = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "missing-primary-block"},
        json=AUTHORED_DRAFT,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "business_context_primary_block_required"


def test_intake_draft_rejects_unknown_tool(client, admin_headers):
    payload = _intake_payload()
    payload["role_context"]["tools"] = ["unknown_workspace"]
    intake = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=payload,
    )
    assert intake.status_code == 201

    response = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "unknown-intake-tool"},
        json=AUTHORED_DRAFT,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "unknown_tool:unknown_workspace"


def test_published_generated_family_anchors_assessment_run_and_launch(
    client,
    admin_headers,
    reviewer_headers,
):
    family = _published_generated_family(
        client,
        admin_headers,
        reviewer_headers,
        idempotency_key="g1-published-family-run",
    )
    created = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Generated family assessment",
            "task_family_id": family["id"],
            "status": "active",
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
                "oral_defense_required": False,
            },
        },
    )
    assert created.status_code == 201, created.text
    run = created.json()
    assert run["task_family_id"] == family["id"]
    assert "assessment_type" not in run

    participant_response = client.post(
        f"/v1/assessment-runs/{run['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Generated candidate",
            "participant_email": "generated@example.com",
        },
    )
    assert participant_response.status_code == 201, participant_response.text
    participant = participant_response.json()
    token = participant["start_url"].split("token=", 1)[1]

    launched = client.post(
        "/v1/assessment-launch",
        json={"token": token},
    )
    assert launched.status_code == 201, launched.text
    launch = launched.json()
    session = session_repository.get_session(UUID(launch["session_id"]))
    assert session is not None
    assert str(session.task_family_id) == family["id"]
    assert session.policy["oral_defense_required"] is False


def test_assessment_run_rejects_unpublished_generated_family(
    client,
    admin_headers,
    reviewer_headers,
):
    family = _published_generated_family(
        client,
        admin_headers,
        reviewer_headers,
        idempotency_key="g1-unpublished-family-run",
    )
    family_record = case_repository.get_task_family(UUID(family["id"]))
    assert family_record is not None
    case_repository.save_task_family(
        family_record.model_copy(
            update={
                "status": "generated",
                "template_lifecycle_status": "draft",
            }
        )
    )

    response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Blocked generated family assessment",
            "task_family_id": family["id"],
            "status": "active",
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Task family must be published before creating an assessment run; "
        "review and publish this family first."
    )


def test_employer_intake_requires_core_task_description_without_legacy_alias(
    client,
    admin_headers,
) -> None:
    payload = _intake_payload()

    created = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=payload,
    )

    assert created.status_code == 201
    assert created.json()["core_task_description"].startswith(
        "The manager prioritizes"
    )
    assert "first_hour_work_description" not in created.json()

    rejected_update = client.patch(
        f"/v1/business-context/packs/{created.json()['id']}",
        headers=admin_headers,
        json={
            "first_hour_work_description": (
                "This legacy field must not be silently ignored."
            )
        },
    )
    assert rejected_update.status_code == 422

    payload["first_hour_work_description"] = payload.pop(
        "core_task_description"
    )
    rejected = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=payload,
    )
    assert rejected.status_code == 422


def test_employer_intake_crud_captures_ws6_contract(client, admin_headers, reviewer_headers):
    created = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert created.status_code == 201
    body = created.json()
    assert body["role_context"]["onet_soc_code"] == "11-1021.00"
    assert body["core_task_description"].startswith(
        "The manager prioritizes"
    )
    assert body["materials_hints"][0] == {
        "name": "queue_snapshot.csv",
        "hint": (
            "queue_snapshot.csv with priority, account tier, wait time, "
            "and policy flag columns"
        ),
    }

    listed = client.get("/v1/business-context/packs", headers=reviewer_headers)
    assert listed.status_code == 200
    assert any(item["id"] == body["id"] for item in listed.json()["items"])

    fetched = client.get(f"/v1/business-context/packs/{body['id']}", headers=reviewer_headers)
    assert fetched.status_code == 200
    assert fetched.json()["role_context"]["business_unit"] == "Customer Operations"

    updated = client.patch(
        f"/v1/business-context/packs/{body['id']}",
        headers=admin_headers,
        json={
            "materials_hints": [
                {
                    "name": "queue_snapshot.csv",
                    "hint": "queue_snapshot.csv with risk flags",
                },
                {
                    "name": "refund_policy.md",
                    "hint": "refund_policy.md with exception rules",
                },
            ],
            "role_context": {
                "onet_soc_code": "11-1021.00",
                "role_level": "frontline manager",
                "business_unit": "Customer Experience",
                "tools": ["dashboard_workspace", "copilot"],
            },
        },
    )
    assert updated.status_code == 200
    assert updated.json()["role_context"]["business_unit"] == "Customer Experience"
    assert updated.json()["materials_hints"] == [
        {
            "name": "queue_snapshot.csv",
            "hint": "queue_snapshot.csv with risk flags",
        },
        {
            "name": "refund_policy.md",
            "hint": "refund_policy.md with exception rules",
        },
    ]


def test_employer_intake_rejects_material_names_with_whitespace(
    client,
    admin_headers,
):
    payload = _intake_payload()
    payload["materials_hints"][0]["name"] = "queue snapshot.csv"

    response = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=payload,
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "validation_error"
    assert response.json()["error_detail"] == "Request validation failed"


def test_intake_to_draft_persists_generated_family_with_guard_diagnostics(client, admin_headers):
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    pack_id = intake.json()["id"]

    accepted = client.post(
        f"/v1/business-context/packs/{pack_id}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws6-intake-draft-1"},
        json=AUTHORED_DRAFT,
    )
    assert accepted.status_code == 202

    result = _job_result(client, accepted.json()["job_id"], admin_headers)
    task_family = result["task_family"]
    diagnostics = task_family["generation_diagnostics"]
    assert task_family["status"] == "generated"
    assert task_family["template_lifecycle_status"] == "draft"
    assert len(task_family["variants"]) == 5
    assert diagnostics["context_pack_id"] == pack_id
    assert diagnostics["source_pack_status"] == "draft"
    assert diagnostics["source_pack_approved_by"] is None
    assert diagnostics["source_pack_origin"] == AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN
    assert diagnostics["generated_by"] == "admin_1"
    assert diagnostics["diversity_passed"] is True
    assert diagnostics["rubric_leakage_detected"] is False
    assert diagnostics["grounding_coverage_score"] >= 0.8
    for variant in task_family["variants"]:
        prompt = variant["prompt"].lower()
        assert "rubric" not in prompt
        assert "round_" not in prompt
        assert "difficulty level" not in prompt

    case = case_repository.get_case(task_family["case_id"])
    assert case is not None
    assert str(case.context_pack_id) == pack_id
    assert case.simulator_block_ids == ["policy_judgment"]
    assert case.blueprint_validation.status == "validated"
    assert case.source_pack_id is not None
    source_pack = source_pack_repository.get_pack(case.source_pack_id)
    assert source_pack is not None
    assert source_pack.status == "draft"
    assert source_pack.approved_by is None
    assert source_pack.approved_at is None
    assert source_pack.permissions["allowed_for_generation"] is True
    assert source_pack.permissions["synthetic_only"] is True


def test_generated_draft_cannot_start_candidate_session_until_published(
    client, admin_headers, reviewer_headers
):
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws6-intake-draft-2"},
        json=AUTHORED_DRAFT,
    )
    assert accepted.status_code == 202
    result = _job_result(client, accepted.json()["job_id"], admin_headers)
    task_family = result["task_family"]
    task_family_id = task_family["id"]
    source_pack_id = task_family["generation_diagnostics"]["source_pack_id"]

    generated_session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert generated_session.status_code == 409
    assert "published" in generated_session.json()["detail"].lower()

    reviewed = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "Named curator approved the generated draft."},
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["generation_diagnostics"]["reviewed_by"] == "hiring_specialist_1"

    approved_session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert approved_session.status_code == 409
    assert "published" in approved_session.json()["detail"].lower()

    _curate_generated_source_pack(client, admin_headers, source_pack_id)

    published = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert published.status_code == 200
    assert published.json()["status"] == "published"
    published_diagnostics = published.json()["generation_diagnostics"]
    assert published_diagnostics["source_pack_approved_by"] is None
    assert published_diagnostics["source_pack_origin"] == AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN

    session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert session.status_code == 201


def test_published_generated_family_seeds_candidate_visible_source_pack_artifacts(
    client, admin_headers, reviewer_headers, candidate_headers
):
    task_family = _published_generated_family(
        client,
        admin_headers,
        reviewer_headers,
        idempotency_key="ws6-intake-draft-artifact-seeding",
    )

    session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": task_family["id"],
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
    _assert_no_generated_reviewer_content(json.dumps(artifacts.json()))
    # The two deliverable templates that publication added for the scoring unit are drafts, not seeded sources.
    templates = [item for item in artifacts.json()["items"] if item["title"].startswith("templates/")]
    assert sorted(item["title"] for item in templates) == ["templates/email.md", "templates/memo.md"]
    items = [item for item in artifacts.json()["items"] if item not in templates]
    titles = {item["title"] for item in items}
    assert titles == {
        "Employer intake brief",
        "AI-use policy",
        "queue_snapshot.csv",
        "refund_policy.md",
        "manager_memo_template.md",
    }
    assert {item["status"] for item in items} == {"source"}
    queue_snapshot = next(item for item in items if item["title"] == "queue_snapshot.csv")
    assert queue_snapshot["latest_revision"]["metadata"]["material_id"] == "queue_snapshot_csv"
    assert queue_snapshot["latest_revision"]["metadata"]["source_pack_id"] == task_family["generation_diagnostics"]["source_pack_id"]
    for item in items:
        detail = client.get(
            f"/v1/sessions/{session.json()['id']}/workspace/artifacts/{item['artifact_id']}",
            headers=candidate_headers,
        )
        assert detail.status_code == 200
        _assert_no_generated_reviewer_content(json.dumps(detail.json()))

    session_detail = client.get(f"/v1/sessions/{session.json()['id']}", headers=candidate_headers)
    assert session_detail.status_code == 200
    _assert_no_generated_reviewer_content(json.dumps(session_detail.json()))


def test_published_generated_family_default_runtime_does_not_seed_source_pack_artifacts(
    client, admin_headers, reviewer_headers, candidate_headers
):
    task_family = _published_generated_family(
        client,
        admin_headers,
        reviewer_headers,
        idempotency_key="ws6-intake-draft-default-runtime-no-artifacts",
    )

    session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": task_family["id"],
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )

    assert session.status_code == 201
    assert session.json()["policy"] == {
        "raw_content_opt_in": False,
        "retention_ttl_days": 1095,
        "assistant_mode": "assessment",
    }
    artifacts = client.get(
        f"/v1/sessions/{session.json()['id']}/workspace/artifacts",
        headers=candidate_headers,
    )
    assert artifacts.status_code == 200
    assert artifacts.json()["items"] == []


def test_placeholder_source_pack_blocks_publish(
    client, admin_headers, reviewer_headers
):
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws6-intake-draft-placeholder-gate"},
        json=AUTHORED_DRAFT,
    )
    assert accepted.status_code == 202
    task_family = _job_result(client, accepted.json()["job_id"], admin_headers)["task_family"]
    task_family_id = task_family["id"]
    source_pack_id = task_family["generation_diagnostics"]["source_pack_id"]

    approved = client.post(
        f"/v1/source-packs/{source_pack_id}/approve",
        headers=admin_headers,
        json={"review_note": "Human approved the placeholder materials."},
    )
    assert approved.status_code == 200
    assert approved.json()["approved_by"] == "admin_1"

    reviewed = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "Named curator approved the generated draft."},
    )
    assert reviewed.status_code == 200

    blocked = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert blocked.status_code == 409
    detail = blocked.json()["detail"]
    assert "generated source pack still has placeholder materials" in detail.lower()
    assert "Employer intake brief" in detail


def test_generated_source_pack_reverted_to_draft_blocks_publish(client, admin_headers, reviewer_headers):
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws6-intake-draft-live-status-gate"},
        json=AUTHORED_DRAFT,
    )
    assert accepted.status_code == 202
    task_family = _job_result(client, accepted.json()["job_id"], admin_headers)["task_family"]
    task_family_id = task_family["id"]
    source_pack_id = task_family["generation_diagnostics"]["source_pack_id"]

    reviewed = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "Named curator approved the generated draft."},
    )
    assert reviewed.status_code == 200

    _curate_generated_source_pack(client, admin_headers, source_pack_id)

    reverted = client.patch(
        f"/v1/source-packs/{source_pack_id}",
        headers=admin_headers,
        json={"reviewer_note_visibility": "packet_included"},
    )
    assert reverted.status_code == 200
    assert reverted.json()["status"] == "draft"

    blocked = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert blocked.status_code == 409
    detail = blocked.json()["detail"]
    assert "generated source pack is not publish-eligible" in detail.lower()
    assert "status is draft" in detail.lower()


def test_generated_source_pack_deleted_after_generation_blocks_publish(client, admin_headers, reviewer_headers):
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws6-intake-draft-live-missing-gate"},
        json=AUTHORED_DRAFT,
    )
    assert accepted.status_code == 202
    task_family = _job_result(client, accepted.json()["job_id"], admin_headers)["task_family"]
    task_family_id = task_family["id"]
    source_pack_id = task_family["generation_diagnostics"]["source_pack_id"]

    reviewed = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "Named curator approved the generated draft."},
    )
    assert reviewed.status_code == 200

    _curate_generated_source_pack(client, admin_headers, source_pack_id)
    with SessionLocal() as db:
        db.execute(delete(SourcePackModel).where(SourcePackModel.id == source_pack_id))
        db.commit()

    blocked = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert blocked.status_code == 409
    detail = blocked.json()["detail"]
    assert "generated source pack is not publish-eligible" in detail.lower()
    assert "not found" in detail.lower()
    assert source_pack_id in detail
