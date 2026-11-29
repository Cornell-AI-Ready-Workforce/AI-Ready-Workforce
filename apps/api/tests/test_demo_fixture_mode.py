

from app.services.jobs import process_jobs_until_empty


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _validate_case(client, headers, case_id: str) -> None:
    response = client.post(f"/v1/cases/{case_id}/validate", headers=headers)
    assert response.status_code == 200


def _create_fixture_task_family(client, headers, *, template_id: str, case_title: str = "Fixture Case") -> tuple[str, dict]:
    case_res = client.post(
        "/v1/cases",
        headers=headers,
        json={
            "title": case_title,
            "scenario": "Fixture scenario",
            "artifacts": [],
            "metrics": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "dashboard_workspace", "copilot"],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]
    validated = client.post(f"/v1/cases/{case_id}/validate", headers=headers)
    assert validated.status_code == 200

    gen_res = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**headers, "Idempotency-Key": f"fixture-generate-{template_id}"},
        json={"mode": "fixture", "template_id": template_id, "variant_count": 12},
    )
    assert gen_res.status_code == 202
    generated = _job_result(client, gen_res.json()["job_id"], headers)
    return generated["task_family"]["id"], generated


def test_generate_fixture_mode_returns_deterministic_family(client, admin_headers):
    case_res = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Fixture Generate Case",
            "scenario": "Fixture scenario",
            "artifacts": [],
            "metrics": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "python_workspace"],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]
    _validate_case(client, admin_headers, case_id)

    gen_res = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "fixture-generate-1"},
        json={"mode": "fixture", "template_id": "tpl_assessment_core_task", "variant_count": 12},
    )
    assert gen_res.status_code == 202

    generated = _job_result(client, gen_res.json()["job_id"], admin_headers)
    task_family = generated["task_family"]
    rubric = generated["rubric"]

    assert task_family["id"]
    assert len(task_family["variants"]) == 12
    first_variant = task_family["variants"][0]
    assert not first_variant["prompt"].startswith("Variant ")
    assert "Theme:" not in first_variant["prompt"]
    assert not first_variant["prompt"].startswith("Work simulation task")
    assert "Focus on" not in first_variant["prompt"]
    assert first_variant["skill"]
    assert first_variant["difficulty_level"]
    assert first_variant["round_hint"]
    assert first_variant["estimated_minutes"] is not None
    assert isinstance(first_variant["deliverables"], list)
    assert first_variant["artifact_refs"] == []
    assert rubric["id"]
    first_dimension = rubric["dimensions"][0]
    assert isinstance(first_dimension["evaluation_points"], list)
    assert isinstance(first_dimension["evidence_signals"], list)
    assert isinstance(first_dimension["common_failure_modes"], list)
    assert isinstance(first_dimension["score_bands"], dict)
    assert isinstance(first_dimension["weight"], float)
    dimensions_by_key = {item["key"]: item for item in rubric["dimensions"]}
    assert dimensions_by_key["task_framing"]["evidence_signals"] == [
        "workspace_artifact_opened",
        "artifact_revision_saved",
    ]
    assert dimensions_by_key["analytical_judgment"]["evidence_signals"] == [
        "sql_query_run",
        "python_code_run",
        "verification_step_completed",
    ]
    assert dimensions_by_key["executive_communication"]["evidence_signals"] == [
        "session_submitted",
        "artifact_revision_saved",
    ]
    dimension_keys = {item["key"] for item in rubric["dimensions"]}
    assert "task_framing" in dimension_keys
    assert "data_hygiene" in dimension_keys
    assert "executive_communication" in dimension_keys
