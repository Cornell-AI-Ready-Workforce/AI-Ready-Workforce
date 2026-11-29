from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
from uuid import UUID

import pytest
import yaml

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.services.generation import validate_authored_content_structure
from app.services.jobs import process_jobs_until_empty
from app.repositories.runtime import (
    case_repository,
    source_pack_repository,
)
from authored_manifest_files import _write_manifest, unit_client
from family_unit import slot_materials
from pipeline_test_client import _TestPipelineClient  # noqa: F401 (other test modules import it from here)

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "apps" / "api" / "scripts"
FRAMEWORK_RUBRIC_KEYS = (
    "delegation",
    "description",
    "discernment",
    "diligence",
    "deliver",
)
def _load_script(name: str):
    script_path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(
        f"authored_manifest_{name}",
        script_path,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _authored_variants() -> list[dict]:
    return [
        {
            "prompt": (
                "Inspect queue.csv in the dashboard workspace and identify the "
                "highest-risk records. Submit a concise triage note grounded in policy.md."
            ),
            "skill": "policy",
            "difficulty_level": "foundation",
            "estimated_minutes": 20,
        },
        {
            "prompt": (
                "Compare the status patterns in queue.csv with the rules in policy.md. "
                "Use copilot to draft, then hand in a verified exception summary."
            ),
            "skill": "policy",
            "difficulty_level": "intermediate",
            "estimated_minutes": 25,
        },
        {
            "prompt": (
                "Audit queue.csv for inconsistent priority decisions and check each "
                "exception against policy.md. Deliver a correction log for the operations lead."
            ),
            "skill": "policy",
            "difficulty_level": "advanced",
            "estimated_minutes": 30,
        },
        {
            "prompt": (
                "Reconcile the open cases in queue.csv with policy.md and explain which "
                "items need escalation. Provide a decision memo with cited evidence."
            ),
            "skill": "policy",
            "difficulty_level": "expert",
            "estimated_minutes": 35,
        },
        {
            "prompt": (
                "Prepare an executive review of queue.csv using policy.md as the governing "
                "source. State the recommended actions, unresolved uncertainty, and next checks."
            ),
            "skill": "policy",
            "difficulty_level": "capstone",
            "estimated_minutes": 40,
        },
    ]


def _authored_near_transfer_variants() -> list[dict]:
    return [
        {
            "prompt": (
                "A weekend support team inherits queue.csv during an outage. "
                "Apply policy.md to route urgent exceptions and leave the incoming "
                "supervisor a reasoned shift handoff."
            ),
            "skill": "policy",
            "difficulty_level": "foundation",
            "estimated_minutes": 20,
        },
        {
            "prompt": (
                "Customer operations disputes the ordering in queue.csv. Check the "
                "thresholds in policy.md, find misrouted requests, and return an "
                "annotated correction plan for the service manager."
            ),
            "skill": "policy",
            "difficulty_level": "intermediate",
            "estimated_minutes": 25,
        },
        {
            "prompt": (
                "A compliance review focuses on aging items in queue.csv. Trace each "
                "recommended escalation to policy.md and produce an audit table with "
                "action, owner, deadline, and evidence."
            ),
            "skill": "policy",
            "difficulty_level": "advanced",
            "estimated_minutes": 30,
        },
        {
            "prompt": (
                "Staffing drops before a holiday closure. Rebalance queue.csv under "
                "policy.md, explain the tradeoffs between urgency and fairness, and "
                "give the next shift a sequenced recovery plan."
            ),
            "skill": "policy",
            "difficulty_level": "expert",
            "estimated_minutes": 35,
        },
        {
            "prompt": (
                "Leadership requests a retrospective after the queue is cleared. "
                "Compare outcomes in queue.csv with policy.md, surface systemic "
                "routing gaps, and propose monitored process changes."
            ),
            "skill": "policy",
            "difficulty_level": "capstone",
            "estimated_minutes": 40,
        },
    ]


def _authored_rubric() -> dict:
    dimensions = []
    for key in FRAMEWORK_RUBRIC_KEYS:
        dimensions.append(
            {
                "key": key,
                "anchor": f"Reviewer observes defensible {key} choices.",
                "evaluation_points": [
                    f"Evidence shows a concrete {key} decision.",
                ],
                "evidence_signals": ["materials_viewed"],
                "common_failure_modes": [
                    f"Work omits a reviewable {key} choice.",
                ],
                "score_bands": {
                    "1": f"Little observable {key} evidence.",
                    "5": f"Consistently strong {key} evidence.",
                },
            }
        )
    return {
        "dimensions": dimensions,
        "failure_modes": ["Submission lacks traceable evidence."],
    }


def _authored_content(
    attempt_keys: tuple[str, ...] = ("attempt_1",),
) -> dict:
    return {
        "attempts": {
            attempt_key: {
                "variants": [
                    {**variant}
                    for variant in (
                        _authored_variants()
                        if attempt_key == "attempt_1"
                        else _authored_near_transfer_variants()
                    )
                ],
            }
            for attempt_key in attempt_keys
        },
        "rubric": _authored_rubric(),
    }


@pytest.mark.parametrize(
    "generation_mode",
    ["offline", {"mode": "authored"}],
)
def test_mint_manifest_rejects_invalid_generation_mode(
    tmp_path: Path,
    generation_mode: object,
) -> None:
    module = _load_script("mint_variant")
    manifest_path = _write_manifest(tmp_path)
    payload = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    payload["generation_mode"] = generation_mode
    manifest_path.write_text(
        yaml.safe_dump(payload, sort_keys=False),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="manifest generation_mode must be 'model' or 'authored'",
    ):
        module.load_manifest(manifest_path)


def test_mint_manifest_rejects_non_string_authored_content_keys(
    tmp_path: Path,
) -> None:
    module = _load_script("mint_variant")
    content = _authored_content()
    content[7] = "unexpected"
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
        authored_content=content,
    )

    with pytest.raises(
        ValueError,
        match="authored_content_invalid:string_keys_required",
    ):
        module.load_manifest(manifest_path)


def test_authored_structure_applies_attempt_scoped_artifact_refs() -> None:
    content = _authored_content(("attempt_1", "attempt_2"))
    content["attempts"]["attempt_1"]["artifact_refs"] = ["request.json"]
    content["attempts"]["attempt_2"]["artifact_refs"] = ["request.md"]

    variant_specs_by_attempt, _ = validate_authored_content_structure(
        content,
        attempt_keys=["attempt_1", "attempt_2"],
        variant_count=5,
        allowed_skills=["policy"],
    )

    assert {
        attempt_key: variant_specs[0]["artifact_refs"]
        for attempt_key, variant_specs in variant_specs_by_attempt
    } == {
        "attempt_1": ["request.json"],
        "attempt_2": ["request.md"],
    }


def test_authored_generator_smoke_skill_passes_mint_and_worker(
    client,
    admin_headers,
    tmp_path: Path,
) -> None:
    module = _load_script("mint_variant")
    content = _authored_content()
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
        authored_content=content,
    )
    payload = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    payload["role_context"]["tools"] = ["dashboard_workspace", "copilot"]
    manifest_path.write_text(
        yaml.safe_dump(payload, sort_keys=False),
        encoding="utf-8",
    )

    manifest = module.load_manifest(manifest_path)
    intake = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=module.build_intake_payload(manifest),
    )
    assert intake.status_code == 201, intake.text
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={
            **admin_headers,
            "Idempotency-Key": "authored-server-valid-skill",
        },
        json=module.build_draft_payload(manifest),
    )
    assert accepted.status_code == 202, accepted.text

    process_jobs_until_empty()

    with SessionLocal() as db:
        job = db.get(JobRunModel, accepted.json()["job_id"])
        assert job is not None
        assert job.status == "completed"


def test_mint_manifest_rejects_skill_outside_server_plan(
    tmp_path: Path,
) -> None:
    module = _load_script("mint_variant")
    content = _authored_content()
    content["attempts"]["attempt_1"]["variants"][0]["skill"] = "dashboard"
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
        authored_content=content,
    )
    payload = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    payload["role_context"]["tools"] = ["dashboard_workspace", "copilot"]
    manifest_path.write_text(
        yaml.safe_dump(payload, sort_keys=False),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match=(
            r"variant_skill_invalid:0:dashboard:"
            r"allowed=communication,policy,prioritization"
        ),
    ):
        module.load_manifest(manifest_path)


def test_mint_manifest_rejects_blueprint_incompatible_tool(
    tmp_path: Path,
) -> None:
    module = _load_script("mint_variant")
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
        authored_content=_authored_content(),
    )
    payload = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    payload["role_context"]["tools"] = ["spreadsheet_workspace", "copilot"]
    payload["constraints"]["primary_block_id"] = "analysis_core"
    manifest_path.write_text(
        yaml.safe_dump(payload, sort_keys=False),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="incompatible_tool:spreadsheet_workspace",
    ):
        module.load_manifest(manifest_path)


def test_mint_manifest_rejects_duplicate_authored_attempt_key(
    tmp_path: Path,
) -> None:
    module = _load_script("mint_variant")
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
        authored_content=_authored_content(),
    )
    manifest_text = manifest_path.read_text(encoding="utf-8")
    attempt_key = "    attempt_1:\n"
    assert manifest_text.count(attempt_key) == 1
    manifest_path.write_text(
        manifest_text.replace(
            attempt_key,
            f"{attempt_key}      variants: []\n{attempt_key}",
            1,
        ),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match=r"duplicate mapping key 'attempt_1'",
    ):
        module.load_manifest(manifest_path)


def test_mint_manifest_reports_unhashable_yaml_key(
    tmp_path: Path,
) -> None:
    module = _load_script("mint_variant")
    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text("? [a, b]\n: value\n", encoding="utf-8")

    with pytest.raises(ValueError, match="found unhashable key") as exc_info:
        module.load_manifest(manifest_path)
    assert str(exc_info.value).startswith("manifest is not valid YAML:")


def test_mint_manifest_requires_content_for_authored_mode(
    tmp_path: Path,
) -> None:
    module = _load_script("mint_variant")
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
    )

    with pytest.raises(
        ValueError,
        match="manifest authored_content is required when generation_mode is authored",
    ):
        module.load_manifest(manifest_path)


def test_mint_manifest_rejects_authored_content_in_model_mode(
    tmp_path: Path,
) -> None:
    module = _load_script("mint_variant")
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="model",
        authored_content=_authored_content(),
    )

    with pytest.raises(
        ValueError,
        match="manifest authored_content requires generation_mode: authored",
    ):
        module.load_manifest(manifest_path)


def test_mint_manifest_rejects_wrong_authored_variant_count(
    tmp_path: Path,
) -> None:
    module = _load_script("mint_variant")
    content = _authored_content()
    content["attempts"]["attempt_1"]["variants"].pop()
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
        authored_content=content,
    )

    with pytest.raises(
        ValueError,
        match="variant_count_mismatch:expected_5_got_4",
    ):
        module.load_manifest(manifest_path)


def test_one_variant_per_authored_attempt_completes_without_a_provider(
    tmp_path: Path,
    client,
    admin_headers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import generation

    def _provider_must_not_be_resolved(**_kwargs):
        raise AssertionError("codesign provider invoked in authored mode")

    monkeypatch.setattr(
        generation,
        "get_codesign_provider",
        _provider_must_not_be_resolved,
    )
    import_module = _load_script("import_authored_assessment")
    import shutil

    package = tmp_path / "assessment"
    shutil.copytree(ROOT / "examples/assessments/mint-manifests/generator-smoke", package)
    manifest_path = package / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text())
    variants = manifest["authored_content"]["attempts"]["attempt_1"]["variants"]
    manifest["authored_content"]["attempts"] = {
        "attempt_1": {"variants": [variants[0]]},
        "attempt_2": {"variants": [variants[1]]},
    }
    manifest["variant_intent"]["variant_count"] = 1
    manifest["flow_config"]["attempt_mode"] = "two_attempt"
    manifest["flow_config"]["attempts"].append({
        "key": "attempt_2", "pack_variant": "near_transfer", "rubric_behavior": "baseline",
    })
    shutil.copytree(package / "materials/attempt_1", package / "materials/attempt_2")
    for material in (package / "materials/attempt_2").rglob("*"):
        if material.is_file() and not material.name.endswith(".metadata.yaml"):
            material.write_text(material.read_text().replace("CS-10", "CS-20"))
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))
    imported = import_module.import_authored_assessment(
        manifest_path=manifest_path,
        client=unit_client(client, admin_headers, manifest_path),
        poll_deadline_seconds=30.0,
        poll_interval=0.01,
        idempotency_suffix=None,
        review_note="Named test curator reviewed the authored assessment.",
    )

    family_id = imported["task_family_id"]
    assert imported["validator_report"]["valid"] is True
    assert imported["publish_status"] == "not_published"
    assert imported["next_step"] == "human_review"
    family = client.get(
        f"/v1/task-families/{family_id}",
        headers=admin_headers,
    )
    assert family.status_code == 200, family.text
    assert len(family.json()["variants"]) == 2
    assert all(
        len(ids) == 1
        for ids in family.json()["generation_diagnostics"][
            "authored_attempt_variant_ids"
        ].values()
    )




@pytest.mark.parametrize(
    ("mutate", "expected_error"),
    [
        (
            lambda dimensions: dimensions.pop(),
            "rubric_dimension_missing:deliver",
        ),
        (
            lambda dimensions: dimensions.append(
                {
                    **dimensions[0],
                    "key": "adaptive_flexibility",
                }
            ),
            "rubric_dimension_unexpected:adaptive_flexibility",
        ),
    ],
)
def test_mint_manifest_rejects_wrong_authored_rubric_dimensions(
    tmp_path: Path,
    mutate,
    expected_error: str,
) -> None:
    module = _load_script("mint_variant")
    content = _authored_content()
    mutate(content["rubric"]["dimensions"])
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
        authored_content=content,
    )

    with pytest.raises(ValueError, match=expected_error):
        module.load_manifest(manifest_path)


def test_mint_manifest_requires_authored_attempt_keys_to_match_flow(
    tmp_path: Path,
) -> None:
    module = _load_script("mint_variant")
    content = _authored_content()
    content["attempts"]["unexpected_attempt"] = content["attempts"].pop(
        "attempt_1"
    )
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
        authored_content=content,
    )

    with pytest.raises(
        ValueError,
        match=(
            "authored_content_attempts_mismatch:"
            "expected=attempt_1:got=unexpected_attempt"
        ),
    ):
        module.load_manifest(manifest_path)


def _create_pending_authored_job(
    *,
    client,
    admin_headers: dict[str, str],
    tmp_path: Path,
    idempotency_key: str,
) -> tuple[str, JobRunModel]:
    module = _load_script("mint_variant")
    manifest = module.load_manifest(
        _write_manifest(
            tmp_path,
            generation_mode="authored",
            authored_content=_authored_content(),
        )
    )
    intake = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=module.build_intake_payload(manifest),
    )
    assert intake.status_code == 201, intake.text
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={
            **admin_headers,
            "Idempotency-Key": idempotency_key,
        },
        json=module.build_draft_payload(manifest),
    )
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["job_id"]
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job is not None
        db.expunge(job)
    return job_id, job


def test_authored_intake_rejects_model_controls(
    client,
    admin_headers,
    tmp_path: Path,
) -> None:
    from app.schemas.intake import IntakeDraftTaskFamilyRequest

    module = _load_script("mint_variant")
    manifest = module.load_manifest(
        _write_manifest(
            tmp_path,
            generation_mode="authored",
            authored_content=_authored_content(),
        )
    )
    intake = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=module.build_intake_payload(manifest),
    )
    assert intake.status_code == 201, intake.text
    draft_payload = module.build_draft_payload(manifest)
    draft_payload["model_override"] = "forbidden-authored-model"

    response = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={
            **admin_headers,
            "Idempotency-Key": "authored-model-controls",
        },
        json=draft_payload,
    )

    assert response.status_code == 422, response.text
    with pytest.raises(
        ValueError,
        match=(
            "model controls are not allowed when generation_mode is authored"
        ),
    ):
        IntakeDraftTaskFamilyRequest.model_validate(draft_payload)


def test_model_generation_cannot_consume_authored_source_pack(
    client,
    admin_headers,
    tmp_path: Path,
) -> None:
    _job_id, authored_job = _create_pending_authored_job(
        client=client,
        admin_headers=admin_headers,
        tmp_path=tmp_path,
        idempotency_key="authored-origin-model-gate",
    )

    source_pack_id = UUID(authored_job.request_payload["source_pack_id"])
    pack = source_pack_repository.get_pack(source_pack_id)
    assert pack is not None
    for pack_status in ("draft", "approved"):
        source_pack_repository.save_pack(
            pack.model_copy(update={"status": pack_status})
        )
        response = client.post(
            f"/v1/cases/{authored_job.target_id}/generate",
            headers={
                **admin_headers,
                "Idempotency-Key": (
                    f"model-on-authored-{pack_status}"
                ),
            },
            json={},
        )

        assert response.status_code == 409, response.text
        assert (
            "authored_manifest source packs require generation_mode authored"
            in response.text
        )


@pytest.mark.parametrize("invalid_origin", [["authored_manifest"], {}])
def test_generated_origin_guard_rejects_non_string_values(
    invalid_origin: object,
) -> None:
    from app.services.source_packs import is_generated_origin

    assert (
        is_generated_origin({"source_pack_origin": invalid_origin})
        is False
    )


def test_authored_job_never_falls_back_to_fixture_mode(
    client,
    admin_headers,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from app.services import generate_job

    job_id, job = _create_pending_authored_job(
        client=client,
        admin_headers=admin_headers,
        tmp_path=tmp_path,
        idempotency_key="authored-fixture-fallback",
    )
    with SessionLocal() as db:
        stored = db.get(JobRunModel, job_id)
        assert stored is not None
        stored.request_payload = {
            **stored.request_payload,
            "mode": "fixture",
        }
        db.commit()

    def _fixture_generation_must_not_run(*_args, **_kwargs):
        raise AssertionError("fixture fallback invoked in authored mode")

    monkeypatch.setattr(
        generate_job,
        "generate_from_fixture",
        _fixture_generation_must_not_run,
    )
    process_jobs_until_empty()

    with SessionLocal() as db:
        stored = db.get(JobRunModel, job.id)
        assert stored is not None
        assert stored.status == "failed_permanent"
        assert stored.attempt_count == 1
        assert stored.error_code == "validation_error"
        assert (
            stored.error_detail
            == "authored_generation_mode_invalid; error_class=ValueError"
        )


def test_authored_job_rejects_changed_live_source_pack_origin(
    client,
    admin_headers,
    tmp_path: Path,
) -> None:
    job_id, job = _create_pending_authored_job(
        client=client,
        admin_headers=admin_headers,
        tmp_path=tmp_path,
        idempotency_key="authored-live-origin-change",
    )
    source_pack_id = UUID(job.request_payload["source_pack_id"])
    pack = source_pack_repository.get_pack(source_pack_id)
    assert pack is not None
    source_pack_repository.save_pack(
        pack.model_copy(
            update={
                "permissions": {
                    **pack.permissions,
                    "source_pack_origin": "generator_intake",
                }
            }
        )
    )

    process_jobs_until_empty()

    with SessionLocal() as db:
        stored = db.get(JobRunModel, job_id)
        assert stored is not None
        assert stored.status == "failed_permanent"
        assert stored.attempt_count == 1
        assert stored.error_code == "validation_error"
        assert (
            stored.error_detail
            == "authored_source_pack_origin_changed; error_class=SourcePackGateError"
        )


def test_authored_internal_failure_keeps_durable_retry_policy(
    client,
    admin_headers,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from app.services import generate_job, jobs

    job_id, _job = _create_pending_authored_job(
        client=client,
        admin_headers=admin_headers,
        tmp_path=tmp_path,
        idempotency_key="authored-transient-retry",
    )

    def _temporary_internal_failure(*_args, **_kwargs):
        raise RuntimeError("temporary authored persistence failure")

    monkeypatch.setattr(
        generate_job,
        "generate_from_authored_case",
        _temporary_internal_failure,
    )
    assert jobs.process_jobs_once() is True

    with SessionLocal() as db:
        stored = db.get(JobRunModel, job_id)
        assert stored is not None
        assert stored.status == "retrying"
        assert stored.attempt_count == 1
        assert stored.error_code == "internal_error"
        assert (
            stored.error_detail
            == "error_class=RuntimeError"
        )


def _assert_no_model_provenance(diagnostics: dict) -> None:
    for key in (
        "model_trace",
        "model_provider",
        "model_id",
        "prompt_hash",
        "rubric_model_trace",
    ):
        assert key not in diagnostics


def test_published_family_sync_updates_authored_content_in_place(
    client,
    admin_headers,
    tmp_path: Path,
) -> None:
    mint_module = _load_script("mint_variant")
    authored_content = _authored_content()
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
        authored_content=authored_content,
    )
    pipeline_client = unit_client(client, admin_headers, manifest_path)
    minted = mint_module.mint_variant(
        manifest_path=manifest_path,
        client=pipeline_client,
        poll_deadline_seconds=30.0,
        poll_interval=0.01,
    )
    family_id = UUID(minted["task_family_id"])
    stored = case_repository.get_task_family(family_id)
    assert stored is not None
    published = stored.model_copy(update={"status": "published"})
    case_repository.save_task_family(published)
    original_variant_ids = [str(variant.id) for variant in published.variants]
    original_rubric_id = str(published.rubric_id)
    updated_content = copy.deepcopy(authored_content)
    updated_content["attempts"]["attempt_1"]["variants"][0]["prompt"] = (
        "Review queue.csv against policy.md, identify the highest-risk cases, "
        "and write an updated handoff that explains every escalation decision."
    )
    updated_content["rubric"]["dimensions"][0]["anchor"] = (
        "Reviewer observes updated, defensible delegation choices."
    )

    response = client.post(
        f"/v1/task-families/{family_id}/activate",
        headers=admin_headers,
        json={
            "variant_count": 5, "authored_content": updated_content,
            "flow_config": yaml.safe_load(manifest_path.read_text())["flow_config"],
            "source_packs": _load_script("curation_sync").load_material_groups(tmp_path / "materials"),
            "review_note": "Named operator approved the complete family.",
        },
    )

    assert response.status_code == 200, response.text
    synced = response.json()
    assert synced["id"] == str(family_id)
    assert synced["status"] == "published"
    assert [variant["id"] for variant in synced["variants"]] == original_variant_ids
    assert synced["variants"][0]["prompt"] == updated_content["attempts"][
        "attempt_1"
    ]["variants"][0]["prompt"]
    assert synced["rubric_id"] == original_rubric_id
    rubric = case_repository.get_rubric(UUID(original_rubric_id))
    assert rubric is not None
    assert rubric.dimensions[0].anchor == updated_content["rubric"]["dimensions"][
        0
    ]["anchor"]


def test_published_family_sync_is_the_only_material_mutation_path(
    client,
    admin_headers,
    tmp_path: Path,
) -> None:
    mint_module = _load_script("mint_variant")
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
        authored_content=_authored_content(),
    )
    minted = mint_module.mint_variant(
        manifest_path=manifest_path,
        client=unit_client(client, admin_headers, manifest_path),
        poll_deadline_seconds=30.0,
        poll_interval=0.01,
    )
    family_id = UUID(minted["task_family_id"])
    stored = case_repository.get_task_family(family_id)
    assert stored is not None
    case_repository.save_task_family(
        stored.model_copy(update={"status": "published"})
    )
    pack_id = stored.flow_config.attempts[0].source_pack_id
    assert pack_id is not None
    materials = [
        {
            "id": "queue_csv",
            "title": "inputs/queue.csv",
            "content": "priority,status\nhigh,updated\n",
            "metadata": {
                "path": "inputs/queue.csv",
                "candidate_visible": True,
                "artifact_type": "csv",
                "deliverable": None,
            },
        },
        {
            "id": "policy_md",
            "title": "inputs/policy.md",
            "content": "Updated synthetic policy.\n",
            "metadata": {
                "path": "inputs/policy.md",
                "candidate_visible": True,
                "artifact_type": "md",
                "deliverable": None,
            },
        },
        *slot_materials(),
    ]

    generic = client.patch(
        f"/v1/source-packs/{pack_id}",
        headers=admin_headers,
        json={"materials": materials},
    )
    assert generic.status_code == 409, generic.text
    assert "published task family" in generic.text

    deprecate = client.post(
        f"/v1/source-packs/{pack_id}/deprecate",
        headers=admin_headers,
    )
    assert deprecate.status_code == 409, deprecate.text
    assert "published task family" in deprecate.text

    response = client.post(
        f"/v1/task-families/{family_id}/activate",
        headers=admin_headers,
        json={
            "variant_count": 5, "authored_content": _authored_content(),
            "flow_config": yaml.safe_load(manifest_path.read_text())["flow_config"],
            "source_packs": {"attempt_1": materials},
            "review_note": "Named operator approved the synchronized materials.",
        },
    )

    assert response.status_code == 200, response.text
    synced = source_pack_repository.get_pack(pack_id).model_dump(mode="json")
    assert synced["id"] == str(pack_id)
    assert synced["status"] == "approved"
    assert synced["approved_by"] == "admin_1"
    assert synced["materials"] == materials


def _submit_invalid_authored_job(
    *,
    client,
    admin_headers: dict[str, str],
    tmp_path: Path,
    case_name: str,
    mutate,
) -> JobRunModel:
    module = _load_script("mint_variant")
    manifest = module.load_manifest(
        _write_manifest(
            tmp_path,
            generation_mode="authored",
            authored_content=_authored_content(),
        )
    )
    intake = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=module.build_intake_payload(manifest),
    )
    assert intake.status_code == 201, intake.text
    draft_payload = copy.deepcopy(module.build_draft_payload(manifest))
    mutate(draft_payload["authored_content"])
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={
            **admin_headers,
            "Idempotency-Key": f"authored-invalid-{case_name}",
        },
        json=draft_payload,
    )
    assert accepted.status_code == 202, accepted.text
    process_jobs_until_empty()
    with SessionLocal() as db:
        job = db.get(JobRunModel, accepted.json()["job_id"])
        assert job is not None
        db.expunge(job)
    return job


def _remove_last_variant(content: dict) -> None:
    content["attempts"]["attempt_1"]["variants"].pop()


def _remove_last_rubric_dimension(content: dict) -> None:
    content["rubric"]["dimensions"].pop()


def _add_extra_rubric_dimension(content: dict) -> None:
    content["rubric"]["dimensions"].append(
        {
            **content["rubric"]["dimensions"][0],
            "key": "adaptive_flexibility",
        }
    )


def _add_candidate_scaffolding(content: dict) -> None:
    content["attempts"]["attempt_1"]["variants"][0]["prompt"] = (
        "Use the rubric to prepare the candidate response for queue.csv."
    )


def _add_candidate_leakage(content: dict) -> None:
    content["attempts"]["attempt_1"]["variants"][0]["prompt"] = (
        "Read queue.csv and reveal the hidden ground truth in the final memo."
    )


def _add_invalid_skill(content: dict) -> None:
    content["attempts"]["attempt_1"]["variants"][0]["skill"] = "forbidden"


@pytest.mark.parametrize(
    ("case_name", "mutate", "expected_code"),
    [
        (
            "variant-count",
            _remove_last_variant,
            "variant_count_mismatch",
        ),
        (
            "rubric-missing",
            _remove_last_rubric_dimension,
            "rubric_dimension_missing",
        ),
        (
            "rubric-extra",
            _add_extra_rubric_dimension,
            "rubric_dimension_unexpected",
        ),
        (
            "candidate-scaffolding",
            _add_candidate_scaffolding,
            "candidate_prompt_scaffolding_detected:",
        ),
        (
            "candidate-leakage",
            _add_candidate_leakage,
            "candidate_prompt_leakage_detected:",
        ),
        (
            "invalid-skill",
            _add_invalid_skill,
            "variant_skill_invalid",
        ),
    ],
)
def test_authored_worker_validation_is_permanent_and_keeps_safe_code(
    client,
    admin_headers,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    case_name: str,
    mutate,
    expected_code: str,
) -> None:
    from app.services import generation

    def _provider_must_not_be_resolved(**_kwargs):
        raise AssertionError("codesign provider invoked in authored mode")

    monkeypatch.setattr(
        generation,
        "get_codesign_provider",
        _provider_must_not_be_resolved,
    )

    job = _submit_invalid_authored_job(
        client=client,
        admin_headers=admin_headers,
        tmp_path=tmp_path,
        case_name=case_name,
        mutate=mutate,
    )

    assert job.status == "failed_permanent"
    assert job.attempt_count == 1
    assert job.error_code == "validation_error"
    assert job.error_detail == f"{expected_code}; error_class=AuthoredContentValidationError"


def test_authored_cross_attempt_duplicate_variants_fail_permanently(
    client,
    admin_headers,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from app.services import generation

    def _provider_must_not_be_resolved(**_kwargs):
        raise AssertionError("codesign provider invoked in authored mode")

    monkeypatch.setattr(
        generation,
        "get_codesign_provider",
        _provider_must_not_be_resolved,
    )
    module = _load_script("mint_variant")
    content = _authored_content(("attempt_1", "attempt_2"))
    content["attempts"]["attempt_2"]["variants"] = copy.deepcopy(
        content["attempts"]["attempt_1"]["variants"]
    )
    manifest = module.load_manifest(
        _write_manifest(
            tmp_path,
            generation_mode="authored",
            authored_content=content,
            attempt_keys=("attempt_1", "attempt_2"),
        )
    )
    intake = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=module.build_intake_payload(manifest),
    )
    assert intake.status_code == 201, intake.text
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={
            **admin_headers,
            "Idempotency-Key": "authored-cross-attempt-duplicate",
        },
        json=module.build_draft_payload(manifest),
    )
    assert accepted.status_code == 202, accepted.text

    process_jobs_until_empty()

    with SessionLocal() as db:
        job = db.get(JobRunModel, accepted.json()["job_id"])
        assert job is not None
        assert job.status == "failed_permanent"
        assert job.attempt_count == 1
        assert job.error_code == "validation_error"
        assert job.error_detail == "variant_diversity_threshold_not_met; error_class=AuthoredContentValidationError"
