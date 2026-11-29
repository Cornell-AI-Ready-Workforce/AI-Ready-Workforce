import json
from uuid import UUID

from helpers import valid_publish_payload

from sqlalchemy import delete

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.instruments import SourcePackModel
from app.providers.registry import invalidate_tenant_provider_cache
from app.providers.smoke_provider import _smoke_variant_briefs_json, _variant_request_spec
from app.services.jobs import process_jobs_once, process_jobs_until_empty
from app.repositories.runtime import (
    case_repository,
    session_repository,
    source_pack_repository,
)
from app.services.source_packs import GENERATED_SOURCE_PACK_ORIGIN
from bound_family import publish_bound
from generated_family import (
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
        json={},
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
        json={},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "unknown_tool:unknown_workspace"


def test_durable_generate_job_uses_single_request_generation_timeout(
    client,
    admin_headers,
    monkeypatch,
):
    from app.core.config import get_settings
    from app.providers import litellm_provider
    from app.providers.registry import invalidate_tenant_provider_cache
    from app.services import generation

    provider_kwargs: list[dict] = []
    completion_kwargs: list[dict] = []
    original_get_codesign_provider = generation.get_codesign_provider
    original_completion = litellm_provider._default_completion_fn

    def _get_codesign_provider(**kwargs):
        provider_kwargs.append(dict(kwargs))
        return original_get_codesign_provider(**kwargs)

    def _completion(**kwargs):
        completion_kwargs.append(dict(kwargs))
        return original_completion(**kwargs)

    settings = get_settings()
    monkeypatch.setattr(
        settings,
        "generation_request_timeout_seconds",
        180.0,
    )
    monkeypatch.setattr(
        generation,
        "get_codesign_provider",
        _get_codesign_provider,
    )
    monkeypatch.setattr(
        litellm_provider,
        "_default_completion_fn",
        _completion,
    )
    invalidate_tenant_provider_cache("tenant_a")
    intake = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=_intake_payload(),
    )
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "single-request-durable-attempt"},
        json={"variant_count": 5},
    )
    assert accepted.status_code == 202

    result = _job_result(client, accepted.json()["job_id"], admin_headers)
    invalidate_tenant_provider_cache("tenant_a")

    assert result["task_family"]["id"]
    assert len(provider_kwargs) == 1
    assert provider_kwargs[0]["max_retries"] == 0
    assert provider_kwargs[0]["request_timeout_seconds"] == 180.0
    assert [call["timeout"] for call in completion_kwargs] == [180.0, 180.0]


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
        json={"variant_count": 5},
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
    assert diagnostics["source_pack_origin"] == GENERATED_SOURCE_PACK_ORIGIN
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


def test_intake_material_synthesis_stays_in_generate_worker_and_persists_real_grounding(
    client, admin_headers, candidate_headers
):
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    pack_id = intake.json()["id"]

    accepted = client.post(
        f"/v1/business-context/packs/{pack_id}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws10-c2-worker-synthesis"},
        json={"variant_count": 5},
    )
    assert accepted.status_code == 202

    source_pack = next(
        pack
        for pack in source_pack_repository.list_packs("tenant_a")
        if pack.permissions.get("context_pack_id") == pack_id
    )
    assert {material.id for material in source_pack.materials} > {"ai_use_policy"}
    assert all(
        material.metadata.get("is_placeholder") is True
        for material in source_pack.materials
        if material.id != "ai_use_policy"
    )

    result = _job_result(client, accepted.json()["job_id"], admin_headers)
    source_pack = source_pack_repository.get_pack(source_pack.id)
    assert source_pack is not None
    assert source_pack.status == "draft"
    assert source_pack.approved_by is None
    assert source_pack.approved_at is None
    assert {material.id for material in source_pack.materials} == {
        "stakeholder_brief",
        "ai_use_policy",
        "hidden_ground_truth",
        "known_failure_cases",
        "queue_snapshot_csv",
        "refund_policy_md",
        "manager_memo_template_md",
    }
    assert all(material.metadata.get("is_placeholder") is not True for material in source_pack.materials)
    assert "Customer Operations" in " ".join(material.content for material in source_pack.materials)
    assert source_pack.permissions["known_failure_cases"]
    assert "synthesized_materials" not in result
    diagnostics = result["task_family"]["generation_diagnostics"]
    assert diagnostics["source_pack_origin"] == GENERATED_SOURCE_PACK_ORIGIN
    assert diagnostics["source_pack_material_count"] == len(source_pack.materials)

    candidate_result = client.get(
        f"/v1/jobs/{accepted.json()['job_id']}/result",
        headers=candidate_headers,
    )
    # Candidates can inspect only jobs targeting their own sessions. Generation
    # jobs target employer-owned context packs and must not disclose existence.
    assert candidate_result.status_code == 404


def test_ungrounded_attempt_resamples_fresh_and_only_persists_second_attempt(
    client, admin_headers, monkeypatch
):
    from app.providers import litellm_provider

    settings = get_settings()
    monkeypatch.setattr(settings, "worker_max_attempts_default", 3)
    monkeypatch.setattr(settings, "worker_retry_base_seconds", 0.0)
    original_completion = litellm_provider._default_completion_fn
    variant_calls = 0
    second_attempt_marker = "Attempt two grounded resample for Customer Operations queue review."

    def _fresh_resample_completion(**kwargs):
        nonlocal variant_calls
        messages = kwargs.get("messages") or []
        prompt = str(messages[-1].get("content", "")) if messages else ""
        spec = _variant_request_spec(prompt)
        if spec is None:
            return original_completion(**kwargs)
        variant_calls += 1
        payload = json.loads(_smoke_variant_briefs_json(spec))
        if variant_calls == 1:
            payload["known_failure_cases"] = [
                "Astronomers chart distant galaxies with telescopes across dark cosmic horizons nightly."
            ]
        else:
            payload["materials"][0]["content"] += f" {second_attempt_marker}"
        return {"choices": [{"message": {"content": json.dumps(payload)}}]}

    monkeypatch.setattr(
        litellm_provider,
        "_default_completion_fn",
        _fresh_resample_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    pack_id = intake.json()["id"]
    accepted = client.post(
        f"/v1/business-context/packs/{pack_id}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "fresh-resample-worker-synthesis"},
        json={"variant_count": 5},
    )
    assert accepted.status_code == 202
    source_pack = next(
        pack
        for pack in source_pack_repository.list_packs("tenant_a")
        if pack.permissions.get("context_pack_id") == pack_id
    )
    initial_materials = source_pack.materials

    try:
        assert process_jobs_once() is True
        first_status = client.get(
            f"/v1/jobs/{accepted.json()['job_id']}",
            headers=admin_headers,
        )
        assert first_status.status_code == 200
        assert first_status.json()["status"] == "retrying"
        assert first_status.json()["attempt_count"] == 1
        assert first_status.json()["last_error_detail"] == (
            "material_synthesis_ungrounded:; error_class=ValueError"
        )
        assert first_status.json()["failed_step"] == "generate_content"
        after_first = source_pack_repository.get_pack(source_pack.id)
        assert after_first is not None
        assert after_first.materials == initial_materials

        assert process_jobs_once() is True
        completed = client.get(
            f"/v1/jobs/{accepted.json()['job_id']}",
            headers=admin_headers,
        )
        assert completed.status_code == 200
        assert completed.json()["status"] == "completed"
        assert completed.json()["attempt_count"] == 2
        assert variant_calls == 2
        persisted = source_pack_repository.get_pack(source_pack.id)
        assert persisted is not None
        persisted_content = " ".join(material.content for material in persisted.materials)
        assert second_attempt_marker in persisted_content
        assert "Astronomers chart distant galaxies" not in persisted_content
        assert all(
            material.metadata.get("is_placeholder") is not True
            for material in persisted.materials
        )
    finally:
        invalidate_tenant_provider_cache("tenant_a")


def test_worker_synthesis_replacement_invalidates_placeholder_approval(client, admin_headers):
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws10-c2-stale-placeholder-approval"},
        json={"variant_count": 5},
    )
    assert accepted.status_code == 202

    source_pack = next(
        pack
        for pack in source_pack_repository.list_packs("tenant_a")
        if pack.permissions.get("context_pack_id") == intake.json()["id"]
    )
    approved = client.post(
        f"/v1/source-packs/{source_pack.id}/approve",
        headers=admin_headers,
        json={"review_note": "Approved the placeholder scaffold before synthesis."},
    )
    assert approved.status_code == 200
    assert approved.json()["approved_by"] == "admin_1"

    _job_result(client, accepted.json()["job_id"], admin_headers)

    persisted = source_pack_repository.get_pack(source_pack.id)
    assert persisted is not None
    assert all(
        material.metadata.get("is_placeholder") is not True
        for material in persisted.materials
    )
    assert persisted.status == "draft"
    assert persisted.approved_by is None
    assert persisted.approved_at is None


def test_worker_rejects_removed_generated_origin_marker(client, admin_headers):
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws10-c2-origin-marker-removed"},
        json={"variant_count": 5},
    )
    assert accepted.status_code == 202

    source_pack = next(
        pack
        for pack in source_pack_repository.list_packs("tenant_a")
        if pack.permissions.get("context_pack_id") == intake.json()["id"]
    )
    approved = client.post(
        f"/v1/source-packs/{source_pack.id}/approve",
        headers=admin_headers,
        json={"review_note": "Approve the pending scaffold before origin-tamper simulation."},
    )
    assert approved.status_code == 200
    source_pack = source_pack_repository.get_pack(source_pack.id)
    assert source_pack is not None
    permissions = dict(source_pack.permissions)
    permissions.pop("source_pack_origin")
    source_pack_repository.save_pack(source_pack.model_copy(update={"permissions": permissions}))

    result = _job_result(client, accepted.json()["job_id"], admin_headers)
    assert result["error_detail"] == "material_synthesis_source_pack_origin_changed; error_class=ValueError"
    persisted = source_pack_repository.get_pack(source_pack.id)
    assert persisted is not None
    assert any(
        material.metadata.get("is_placeholder") is True
        for material in persisted.materials
    )


def test_intake_generated_case_can_regenerate_with_persisted_synthesis_snapshot(
    client, admin_headers
):
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    first = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws10-c2-initial-generation"},
        json={"variant_count": 5},
    )
    assert first.status_code == 202
    first_result = _job_result(client, first.json()["job_id"], admin_headers)
    case_id = first_result["task_family"]["case_id"]

    regenerated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "ws10-c2-regeneration"},
        json={"mode": "live", "variant_count": 5},
    )
    assert regenerated.status_code == 202
    regenerated_result = _job_result(client, regenerated.json()["job_id"], admin_headers)

    assert regenerated_result["task_family"]["generation_diagnostics"][
        "source_pack_origin"
    ] == GENERATED_SOURCE_PACK_ORIGIN
    source_pack = source_pack_repository.list_packs("tenant_a")[0]
    assert all(
        material.metadata.get("is_placeholder") is not True
        for material in source_pack.materials
    )


def test_regeneration_rejects_approved_synthesized_pack_without_mutating_published_family(
    client, admin_headers, reviewer_headers
):
    published = _published_generated_family(
        client,
        admin_headers,
        reviewer_headers,
        idempotency_key="ws10-c2-published-before-regeneration",
    )
    source_pack_id = published["generation_diagnostics"]["source_pack_id"]
    source_pack_before = source_pack_repository.get_pack(UUID(source_pack_id))
    assert source_pack_before is not None
    assert source_pack_before.status == "approved"

    regenerated = client.post(
        f"/v1/cases/{published['case_id']}/generate",
        headers={**admin_headers, "Idempotency-Key": "ws10-c2-reject-published-regeneration"},
        json={"mode": "live", "variant_count": 5},
    )
    assert regenerated.status_code == 202
    result = _job_result(client, regenerated.json()["job_id"], admin_headers)
    assert result["error_detail"] == "material_synthesis_source_pack_approved; error_class=ValueError"

    source_pack_after = source_pack_repository.get_pack(UUID(source_pack_id))
    assert source_pack_after is not None
    assert source_pack_after.materials == source_pack_before.materials
    assert source_pack_after.status == "approved"
    assert source_pack_after.approved_by == source_pack_before.approved_by
    session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": published["id"],
            "candidate_id": "candidate_after_rejected_regeneration",
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert session.status_code == 201


def test_incomplete_worker_synthesis_fails_generate_job_without_placeholder_success(
    client, admin_headers, candidate_headers, monkeypatch
):
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_max_attempts_default", 1)

    def _incomplete_codesign_completion(**kwargs):
        messages = kwargs.get("messages") or []
        prompt = str(messages[-1].get("content", "")) if messages else ""
        spec = _variant_request_spec(prompt)
        if spec is not None:
            payload = json.loads(_smoke_variant_briefs_json(spec))
            payload.pop("materials", None)
            payload.pop("hidden_ground_truth", None)
            payload.pop("known_failure_cases", None)
            return {"choices": [{"message": {"content": json.dumps(payload)}}]}
        return {"choices": [{"message": {"content": prompt}}]}

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        _incomplete_codesign_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws10-c2-incomplete-synthesis"},
        json={"variant_count": 5},
    )
    assert accepted.status_code == 202

    process_jobs_until_empty()
    # The mocked provider is intentionally incomplete. Clear the cached
    # provider before assertions so a failing assertion cannot poison later
    # tests in this module after monkeypatch restores the completion function.
    invalidate_tenant_provider_cache("tenant_a")

    status = client.get(f"/v1/jobs/{accepted.json()['job_id']}", headers=admin_headers)
    assert status.status_code == 200
    assert status.json()["status"] == "failed_permanent"
    assert status.json()["last_error_detail"] == "material_synthesis_missing:; error_class=ValueError"
    candidate_status = client.get(
        f"/v1/jobs/{accepted.json()['job_id']}", headers=candidate_headers
    )
    assert candidate_status.status_code == 404
    candidate_result = client.get(
        f"/v1/jobs/{accepted.json()['job_id']}/result",
        headers=candidate_headers,
    )
    assert candidate_result.status_code == 404
    source_pack = source_pack_repository.list_packs("tenant_a")[0]
    assert any(material.metadata.get("is_placeholder") is True for material in source_pack.materials)


def test_generated_draft_cannot_start_candidate_session_until_published(
    client, admin_headers, reviewer_headers
):
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws6-intake-draft-2"},
        json={"variant_count": 5},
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
    assert published_diagnostics["source_pack_origin"] == GENERATED_SOURCE_PACK_ORIGIN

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
    assert not titles & {"Draft materials plan", "Reviewer-only grounding notes", "Known failure cases"}
    assert {item["status"] for item in items} == {"source"}
    payload_text = str(artifacts.json())
    assert "materials_plan" not in payload_text
    assert "hidden_ground_truth" not in payload_text
    assert "Known failure cases" not in payload_text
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


def test_synthesis_did_not_complete_placeholder_source_pack_blocks_publish(
    client, admin_headers, reviewer_headers
):
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "ws6-intake-draft-placeholder-gate"},
        json={"variant_count": 5},
    )
    assert accepted.status_code == 202
    task_family = _job_result(client, accepted.json()["job_id"], admin_headers)["task_family"]
    task_family_id = task_family["id"]
    source_pack_id = task_family["generation_diagnostics"]["source_pack_id"]

    fetched = client.get(f"/v1/source-packs/{source_pack_id}", headers=admin_headers)
    assert fetched.status_code == 200
    materials = fetched.json()["materials"]
    assert all(
        (material.get("metadata") or {}).get("is_placeholder") is not True
        for material in materials
    )
    stakeholder = next(material for material in materials if material["id"] == "stakeholder_brief")
    stakeholder["metadata"] = {
        **(stakeholder.get("metadata") or {}),
        "is_placeholder": True,
    }
    updated = client.patch(
        f"/v1/source-packs/{source_pack_id}",
        headers=admin_headers,
        json={"materials": materials},
    )
    assert updated.status_code == 200

    approved = client.post(
        f"/v1/source-packs/{source_pack_id}/approve",
        headers=admin_headers,
        json={"review_note": "Human approved although synthesis did not complete."},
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
        json={"variant_count": 5},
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
        json={"variant_count": 5},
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
