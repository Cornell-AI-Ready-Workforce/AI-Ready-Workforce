from helpers import valid_publish_payload
from app.services.jobs import process_jobs_until_empty
from bound_family import publish_bound


def _approved_source_pack_id(client, admin_headers, suffix="case-blueprint"):
    payload = {
        "title": f"Facilitator feedback source pack {suffix}",
        "description": "Approved source material for tenant-scoped written-feedback simulation tests.",
        "source_type": "facilitator_feedback",
        "materials": [
            {
                "id": f"feedback-{suffix}",
                "title": "Feedback sample",
                "content": "Facilitator feedback should cite learner evidence and provide next steps.",
                "metadata": {"program": "tenant_training_program"},
            }
        ],
        "permissions": {
            "allowed_for_generation": True,
            "approved_by": "Rene",
            "source_pack_owner": "Rene",
            "source_pack_version": f"facilitator-feedback-{suffix}-v1",
        },
        "retention_ttl_days": 30,
        "reviewer_note_visibility": "staff_only",
    }
    created = client.post("/v1/source-packs", headers=admin_headers, json=payload)
    assert created.status_code == 201
    pack_id = created.json()["id"]
    approved = client.post(
        f"/v1/source-packs/{pack_id}/approve",
        headers=admin_headers,
        json={"review_note": "approved for test"},
    )
    assert approved.status_code == 200
    return pack_id


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def test_validate_case_requires_an_explicit_blueprint(client, admin_headers):
    created = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Ambiguous review request",
            "scenario": "Review the evidence and recommend next steps.",
        },
    )

    assert created.status_code == 201
    assert created.json()["blueprint_validation"]["status"] == "draft"
    assert created.json()["simulator_block_ids"] == []

    validated = client.post(
        f"/v1/cases/{created.json()['id']}/validate",
        headers=admin_headers,
    )

    assert validated.status_code == 409
    assert "missing_primary_block" in validated.json()["detail"]


def test_validate_case_rejects_unknown_tools(client, admin_headers):
    created = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Explicit tool validation",
            "scenario": "Validate only registered Workspace tools.",
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["future_unregistered_workspace"],
        },
    )

    assert created.status_code == 201
    validated = client.post(
        f"/v1/cases/{created.json()['id']}/validate",
        headers=admin_headers,
    )

    assert validated.status_code == 409
    assert "unknown_tool:future_unregistered_workspace" in validated.json()["detail"]


def test_validate_case_compiles_blueprint_summary_and_runtime_fields(client, admin_headers):
    created = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Assessment Quality Builder Case",
            "scenario": "Build a growth recommendation with a defendable analysis and readout.",
            "simulator_template_id": "tpl_assessment_quality",
            "simulator_block_ids": ["analysis_core", "slides_readout", "oral_defense"],
            "simulator_tool_ids": [
                "sql_workspace",
                "python_workspace",
                "dashboard_workspace",
                "slides_workspace",
                "oral_workspace",
                "copilot",
            ],
        },
    )
    assert created.status_code == 201
    case_id = created.json()["id"]
    assert created.json()["blueprint_validation"]["status"] == "draft"

    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)

    assert validated.status_code == 200
    payload = validated.json()
    assert payload["status"] == "validated"
    assert payload["blueprint_validation"]["status"] == "validated"
    assert payload["assessment_format"] == "analysis_simulation"
    assert payload["allowed_tools"] == [
        "sql_workspace",
        "python_workspace",
        "dashboard_workspace",
        "slides_workspace",
        "oral_workspace",
        "copilot",
    ]
    assert payload["blueprint_summary"]["workspace_modes"] == ["sql", "python", "dashboard", "slides", "oral"]
    assert "slides" in payload["blueprint_summary"]["deliverable_types"]
    assert "oral_packet" in payload["blueprint_summary"]["deliverable_types"]
    assert "oral_communication" in payload["blueprint_summary"]["rubric_dimension_keys"]
    assert len(payload["parts"]) >= 3


def test_candidate_session_exposes_approved_native_html_work_surface(client, admin_headers, candidate_headers):
    created = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "HTML Customer Support Sample",
            "scenario": "Complete the customer support work sample in an approved HTML surface.",
            "simulator_block_ids": ["policy_judgment"],
            "simulator_tool_ids": ["html_workspace", "copilot"],
            "artifacts": [
                {
                    "type": "html",
                    "name": "customer_support_sample.html",
                    "title": "Customer support policy triage",
                    "description": "Candidate-facing HTML work surface.",
                    "approval_status": "approved",
                    "content": "<!doctype html><html><body><main>Policy triage sample</main></body></html>",
                }
            ],
        },
    )
    assert created.status_code == 201
    case_id = created.json()["id"]
    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200
    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "native-html-work-surface-generate"},
        json={"mode": "fixture", "template_id": "tpl_customer_support_judgment"},
    )
    assert generated.status_code == 202
    task_family_id = _job_result(client, generated.json()["job_id"], admin_headers)["task_family"]["id"]
    reviewed = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=admin_headers,
        json={"decision": "approve", "review_note": "native HTML surface approved"},
    )
    assert reviewed.status_code == 200
    published = publish_bound(
        client, task_family_id,
        headers=admin_headers,
        json=valid_publish_payload(),
    )
    assert published.status_code == 200
    session = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert session.status_code == 201

    detail = client.get(f"/v1/sessions/{session.json()['id']}", headers=candidate_headers)

    assert detail.status_code == 200
    payload = detail.json()
    assert payload["workspace_modes"] == ["html"]
    surface = payload["policy"]["html_work_surface"]
    assert surface["title"] == "Customer support policy triage"
    assert surface["sourceId"] == "customer_support_sample.html"
    assert "Policy triage sample" in surface["html"]
    # Integrity metadata is always present; sha256 is computed from the html.
    import hashlib

    expected_sha = hashlib.sha256(surface["html"].encode("utf-8")).hexdigest()
    assert surface["sha256"] == expected_sha
    assert surface["sandboxFlags"] == ["allow-scripts"]
    assert surface["allowedOrigins"] == []
    assert surface["cspProfile"] == "assessment_sample_locked_v1"
    assert surface["postmessageSchemaVersion"] == "2.0"
    # No approved_sha256 stored on the artifact, so the surface is not yet
    # cleared for external dry-run use.
    assert surface["approvedForExternalDryRun"] is False


def test_html_artifact_sha256_mismatch_returns_409(client, admin_headers, candidate_headers):
    import hashlib

    html_body = "<!doctype html><html><body><main>Approved triage</main></body></html>"
    wrong_sha = hashlib.sha256(b"different bytes").hexdigest()

    created = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "HTML Integrity Sample",
            "scenario": "Verify that stored html artifact sha256 must match served html.",
            "simulator_block_ids": ["policy_judgment"],
            "simulator_tool_ids": ["html_workspace", "copilot"],
            "artifacts": [
                {
                    "type": "html",
                    "name": "integrity_sample.html",
                    "title": "Integrity sample",
                    "description": "Sha256-pinned candidate work surface.",
                    "approval_status": "approved",
                    "content": html_body,
                    "approved_sha256": wrong_sha,
                }
            ],
        },
    )
    assert created.status_code == 201
    case_id = created.json()["id"]
    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200
    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "html-integrity-mismatch-generate"},
        json={"mode": "fixture", "template_id": "tpl_customer_support_judgment"},
    )
    assert generated.status_code == 202
    task_family_id = _job_result(client, generated.json()["job_id"], admin_headers)["task_family"]["id"]
    reviewed = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=admin_headers,
        json={"decision": "approve", "review_note": "approved"},
    )
    assert reviewed.status_code == 200
    published = publish_bound(
        client, task_family_id,
        headers=admin_headers,
        json=valid_publish_payload(),
    )
    assert published.status_code == 200
    session = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert session.status_code == 201

    detail = client.get(f"/v1/sessions/{session.json()['id']}", headers=candidate_headers)

    assert detail.status_code == 409
    body = detail.json()
    assert body["error_code"] == "html_artifact_integrity_failed"
    assert "html_artifact_integrity_failed" in body["detail"]


def test_html_artifact_matched_sha256_marks_approved_for_external_dry_run(
    client, admin_headers, candidate_headers
):
    import hashlib

    html_body = "<!doctype html><html><body><main>Pinned triage</main></body></html>"
    correct_sha = hashlib.sha256(html_body.encode("utf-8")).hexdigest()

    created = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "HTML Pinned Sample",
            "scenario": "Verify pinned sha256 surfaces approved_for_external_dry_run.",
            "simulator_block_ids": ["policy_judgment"],
            "simulator_tool_ids": ["html_workspace", "copilot"],
            "artifacts": [
                {
                    "type": "html",
                    "name": "pinned_sample.html",
                    "title": "Pinned sample",
                    "description": "Sha256-pinned candidate work surface, approved for dry run.",
                    "approval_status": "approved",
                    "content": html_body,
                    "approved_sha256": correct_sha,
                    "approved_for_external_dry_run": True,
                    "allowed_origins": ["https://aiw.example"],
                }
            ],
        },
    )
    assert created.status_code == 201
    case_id = created.json()["id"]
    assert client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers).status_code == 200
    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "html-pinned-generate"},
        json={"mode": "fixture", "template_id": "tpl_customer_support_judgment"},
    )
    assert generated.status_code == 202
    task_family_id = _job_result(client, generated.json()["job_id"], admin_headers)["task_family"]["id"]
    assert client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=admin_headers,
        json={"decision": "approve", "review_note": "approved"},
    ).status_code == 200
    assert publish_bound(
        client, task_family_id,
        headers=admin_headers,
        json=valid_publish_payload(),
    ).status_code == 200
    session = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert session.status_code == 201

    detail = client.get(f"/v1/sessions/{session.json()['id']}", headers=candidate_headers)
    assert detail.status_code == 200
    surface = detail.json()["policy"]["html_work_surface"]
    assert surface["sha256"] == correct_sha
    assert surface["approvedForExternalDryRun"] is True
    assert surface["allowedOrigins"] == ["https://aiw.example"]


def test_validate_case_rejects_incompatible_primary_blocks(client, admin_headers):
    created = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Broken Builder Case",
            "scenario": "Mix unrelated simulator families in a single draft.",
            "simulator_block_ids": ["analysis_core", "written_feedback_review"],
            "simulator_tool_ids": ["sql_workspace", "dashboard_workspace", "copilot"],
        },
    )
    assert created.status_code == 201

    response = client.post(f"/v1/cases/{created.json()['id']}/validate", headers=admin_headers)

    assert response.status_code == 409
    assert response.json()["error_code"] == "blueprint_validation_failed"
    assert "incompatible" in response.json()["detail"].lower()


def test_generate_case_rejects_unvalidated_explicit_builder_draft(client, admin_headers):
    created = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Draft Builder Case",
            "scenario": "This draft should not generate until it is validated.",
            "simulator_block_ids": ["analysis_core", "slides_readout"],
            "simulator_tool_ids": ["sql_workspace", "dashboard_workspace", "slides_workspace", "copilot"],
        },
    )
    assert created.status_code == 201

    response = client.post(
        f"/v1/cases/{created.json()['id']}/generate",
        headers={**admin_headers, "Idempotency-Key": "draft-builder-generate"},
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "case_blueprint_not_validated"


def test_generate_case_uses_role_tailored_framework_rubric_for_facilitator_simulation(
    client, admin_headers, reviewer_headers
):
    source_pack_id = _approved_source_pack_id(client, admin_headers, "blueprint-rubric")
    created = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Facilitator Feedback Builder Case",
            "scenario": "Review learner work and rewrite facilitator feedback without outsourcing judgment.",
            "simulator_block_ids": ["written_feedback_review"],
            "simulator_tool_ids": ["dashboard_workspace", "copilot"],
            "source_pack_id": source_pack_id,
        },
    )
    assert created.status_code == 201
    case_id = created.json()["id"]
    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200

    gen = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "facilitator-builder-generate"},
    )
    assert gen.status_code == 202
    result = _job_result(client, gen.json()["job_id"], admin_headers)

    task_family = result["task_family"]
    rubric = result["rubric"]
    assert task_family["generation_diagnostics"]["blueprint_summary"]["workspace_modes"] == ["dashboard"]
    assert all(variant["skill"] in {"feedback", "judgment", "communication"} for variant in task_family["variants"])
    dimensions = rubric["dimensions"]
    assert {item["key"] for item in dimensions} == {
        "delegation",
        "description",
        "discernment",
        "diligence",
        "deliver",
    }
    assert {item["key"]: item["weight"] for item in dimensions} == {
        "delegation": 1.0,
        "description": 1.0,
        "discernment": 1.0,
        "diligence": 1.0,
        "deliver": 1.0,
    }
    assert all(item["score_role"] == "primary" for item in dimensions)
    for dimension in dimensions:
        assert dimension["anchor"]
        assert dimension["evaluation_points"]
        assert dimension["evidence_signals"]
        assert dimension["common_failure_modes"]
        assert {"1", "5"} <= set(dimension["score_bands"])

    review = client.post(
        f"/v1/task-families/{task_family['id']}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review.status_code == 200
    publish = publish_bound(
        client, task_family['id'],
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert publish.status_code == 200

    session = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": task_family["id"],
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert session.status_code == 201

    detail = client.get(f"/v1/sessions/{session.json()['id']}", headers=admin_headers)
    assert detail.status_code == 200
    assert detail.json()["workspace_modes"] == ["dashboard"]
