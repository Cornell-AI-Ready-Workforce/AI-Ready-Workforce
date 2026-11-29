"""Authored mint, curation and human publication gates, with the default HTML formats (H34)."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.models.model_calls import LLMCallRecordModel
from app.repositories.runtime import case_repository, source_pack_repository
from helpers import valid_publish_payload
from authored_manifest_files import unit_client
from test_authored_manifest_generation import (
    FRAMEWORK_RUBRIC_KEYS, _assert_no_model_provenance, _authored_content, _load_script, _write_manifest,
)
from bound_family import publish_bound


def test_authored_manifest_mints_provider_free_then_requires_curation_and_human(
    client,
    admin_headers,
    reviewer_headers,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from app.services import generate_job, generation

    def _provider_must_not_be_resolved(**_kwargs):
        raise AssertionError("codesign provider invoked in authored mode")

    def _memory_projection_must_not_run(*_args, **_kwargs):
        raise AssertionError(
            "embedding-backed memory projection invoked during authored generation"
        )

    monkeypatch.setattr(
        generation,
        "get_codesign_provider",
        _provider_must_not_be_resolved,
    )
    monkeypatch.setattr(
        generate_job,
        "sync_task_family_memory",
        _memory_projection_must_not_run,
    )
    mint_module = _load_script("mint_variant")
    curation_module = _load_script("curation_sync")
    attempt_keys = ("attempt_1", "attempt_2")
    manifest_path = _write_manifest(
        tmp_path,
        generation_mode="authored",
        authored_content=_authored_content(attempt_keys),
        attempt_keys=attempt_keys,
    )
    pipeline_client = unit_client(client, admin_headers, manifest_path)

    minted = mint_module.mint_variant(
        manifest_path=manifest_path,
        client=pipeline_client,
        poll_deadline_seconds=30.0,
        poll_interval=0.01,
    )

    family_id = minted["task_family_id"]
    job_id = minted["generation_job_id"]
    assert minted["validator_report"]["valid"] is False
    assert minted["validator_report"]["error"].startswith(
        "source_pack_placeholders_present:attempt_1:"
    )
    family_response = client.get(
        f"/v1/task-families/{family_id}",
        headers=admin_headers,
    )
    assert family_response.status_code == 200, family_response.text
    family = family_response.json()
    diagnostics = family["generation_diagnostics"]
    assert family["status"] == "generated"
    assert family["template_lifecycle_status"] == "draft"
    assert len(family["variants"]) == 10
    assert [variant["round_hint"] for variant in family["variants"]] == [
        "round_1",
        "round_2",
        "round_3",
        "round_1",
        "round_2",
        "round_3",
        "round_1",
        "round_2",
        "round_3",
        "round_1",
    ]
    assert diagnostics["source_pack_origin"] == "authored_manifest"
    assert diagnostics["generation_mode"] == "authored"
    assert set(diagnostics["authored_attempt_variant_ids"]) == set(
        attempt_keys
    )
    assert all(
        len(diagnostics["authored_attempt_variant_ids"][key]) == 5
        for key in attempt_keys
    )
    for attempt in family["flow_config"]["attempts"]:
        assert attempt["task_variant_id"] == (
            diagnostics["authored_attempt_variant_ids"][attempt["key"]][0]
        )
    rubric = case_repository.get_rubric(UUID(family["rubric_id"]))
    assert rubric is not None
    assert [dimension.key for dimension in rubric.dimensions] == list(
        FRAMEWORK_RUBRIC_KEYS
    )
    _assert_no_model_provenance(diagnostics)
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job is not None
        assert not {
            "model_override",
            "reasoning_effort",
            "thinking_budget_tokens",
        }.intersection(job.request_payload)
        call_records = (
            db.execute(
                select(LLMCallRecordModel).where(
                    LLMCallRecordModel.job_id == job_id
                )
            )
            .scalars()
            .all()
        )
    assert call_records == []

    # The manifest sets no material_formats, so curation converts the Markdown source (H34) and,
    # because it has no script, stamps it without a browser load.
    assert family["flow_config"]["material_formats"] == "html_v1"
    curated = curation_module.curate_family(
        family_id=family_id,
        materials_dir=tmp_path / "materials",
        client=pipeline_client,
        review_note="Named test curator synchronized synthetic materials.",
    )

    assert curated["validator_report"]["valid"] is True
    for attempt in family["flow_config"]["attempts"]:
        formats = {material.id: material.metadata.get("content_mode") for material in
                   source_pack_repository.get_pack(UUID(attempt["source_pack_id"])).materials}
        assert formats == {"queue_csv": None, "policy_md": "source_html_v1", "memo": "output_html_v1",
                           "email": "output_html_v1"}
    reviewed = client.post(
        f"/v1/task-families/{family_id}/review",
        headers=reviewer_headers,
        json={
            "decision": "approve",
            "review_note": "Named reviewer approved the synthetic authored family.",
        },
    )
    assert reviewed.status_code == 200, reviewed.text

    stored_family = case_repository.get_task_family(UUID(family_id))
    assert stored_family is not None
    original_diagnostics = dict(stored_family.generation_diagnostics)
    case_repository.save_task_family(
        stored_family.model_copy(
            update={
                "generation_diagnostics": {
                    **original_diagnostics,
                    "model_id": "forbidden-authored-model",
                }
            }
        )
    )
    model_provenance_blocked = publish_bound(
        client, family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert model_provenance_blocked.status_code == 400
    assert (
        "authored provenance must not include model id"
        in model_provenance_blocked.text
    )
    case_repository.save_task_family(
        stored_family.model_copy(
            update={"generation_diagnostics": original_diagnostics}
        )
    )

    source_pack_id = UUID(
        reviewed.json()["flow_config"]["attempts"][0]["source_pack_id"]
    )
    source_pack = source_pack_repository.get_pack(source_pack_id)
    assert source_pack is not None
    named_approver = source_pack.approved_by
    assert named_approver
    source_pack_repository.save_pack(
        source_pack.model_copy(update={"approved_by": None})
    )
    blocked = publish_bound(
        client, family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert blocked.status_code == 409, blocked.text
    assert "not a named human" in blocked.json()["detail"]

    source_pack_repository.save_pack(
        source_pack.model_copy(update={"approved_by": named_approver})
    )
    published = publish_bound(
        client, family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"
