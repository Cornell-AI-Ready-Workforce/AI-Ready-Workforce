from __future__ import annotations

from uuid import UUID

from helpers import valid_publish_payload

from app.services.jobs import process_jobs_until_empty
from app.core.source_html import check_source_stamp
from app.repositories.runtime import (
    case_repository,
    session_repository,
    source_pack_repository,
)
from bound_family import publish_bound


def _intake_payload() -> dict:
    return {
        "name": "Customer Operations Escalation Manager",
        "role_focus": "customer_operations_manager",
        "role_context": {
            "role_level": "frontline manager",
            "business_unit": "Customer Operations",
            "tools": ["dashboard_workspace", "copilot"],
        },
        "job_description": (
            "Managers review risky support queues, reconcile policy constraints, "
            "and write escalation-ready recommendations."
        ),
        "core_task_description": (
            "Review a queue snapshot, identify escalations, check policy "
            "exceptions, and draft a concise action memo."
        ),
        "materials_hints": [
            {
                "name": "queue_snapshot.csv",
                "hint": "queue_snapshot.csv with priority and policy flags",
            },
            {
                "name": "refund_policy.md",
                "hint": "refund_policy.md with exception rules",
            },
            {
                "name": "manager_memo_template.md",
                "hint": "manager_memo_template.md for the final note",
            },
        ],
        "constraints": {
            "timebox_minutes": 45,
            "synthetic_only": True,
            "primary_block_id": "policy_judgment",
        },
    }


def _job_result(client, job_id: str, headers: dict[str, str]) -> dict:
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed", response.text
    return response.json()["result"]


def _curate_and_approve_pack(
    client,
    headers: dict[str, str],
    source_pack_id: str,
) -> None:
    fetched = client.get(f"/v1/source-packs/{source_pack_id}", headers=headers)
    assert fetched.status_code == 200, fetched.text
    materials = []
    for material in fetched.json()["materials"]:
        metadata = dict(material.get("metadata") or {})
        metadata.pop("is_placeholder", None)
        materials.append({**material, "metadata": metadata})
    updated = client.patch(
        f"/v1/source-packs/{source_pack_id}",
        headers=headers,
        json={"materials": materials},
    )
    assert updated.status_code == 200, updated.text
    approved = client.post(
        f"/v1/source-packs/{source_pack_id}/approve",
        headers=headers,
        json={"review_note": "Named curator reviewed this attempt pack."},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["approved_by"] == "admin_1"


def test_generated_flow_creates_curates_publishes_and_snapshots_declared_form_b(
    client,
    admin_headers,
    reviewer_headers,
    monkeypatch,
) -> None:
    from app.services import generator_intake

    policy_sentinel = "\u2003AI policy café — preserve exactly.\u00a0\n"
    original_source_pack_materials = generator_intake._source_pack_materials

    def source_pack_materials_with_sentinel(pack):
        return [
            material.model_copy(update={"content": policy_sentinel})
            if material.id == "ai_use_policy"
            else material
            for material in original_source_pack_materials(pack)
        ]

    monkeypatch.setattr(
        generator_intake,
        "_source_pack_materials",
        source_pack_materials_with_sentinel,
    )
    intake = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json=_intake_payload(),
    )
    assert intake.status_code == 201, intake.text

    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={
            **admin_headers,
            "Idempotency-Key": "generated-two-attempt-declaration",
        },
        json={
            "variant_count": 5,
            "flow_config": {
                "attempt_mode": "two_attempt",
                "allow_single_attempt": True,
                "attempts": [
                    {
                        "key": "attempt_1",
                        "pack_variant": "control",
                        "rubric_behavior": "baseline",
                    },
                    {
                        "key": "attempt_2",
                        "pack_variant": "form_b",
                        "rubric_behavior": "baseline",
                    },
                ],
            },
        },
    )
    assert accepted.status_code == 202, accepted.text
    family = _job_result(
        client,
        accepted.json()["job_id"],
        admin_headers,
    )["task_family"]

    flow = family["flow_config"]
    assert flow["attempt_mode"] == "two_attempt"
    assert [attempt["pack_variant"] for attempt in flow["attempts"]] == [
        "control",
        "form_b",
    ]
    assert all(attempt["source_pack_id"] for attempt in flow["attempts"])
    assert len({attempt["source_pack_id"] for attempt in flow["attempts"]}) == 2
    assert all(attempt["task_variant_id"] for attempt in flow["attempts"])

    baseline_pack = source_pack_repository.get_pack(
        UUID(flow["attempts"][0]["source_pack_id"])
    )
    form_b_pack = source_pack_repository.get_pack(
        UUID(flow["attempts"][1]["source_pack_id"])
    )
    assert baseline_pack is not None
    assert form_b_pack is not None
    form_b_by_id = {material.id: material for material in form_b_pack.materials}
    assert form_b_by_id["ai_use_policy"].content == policy_sentinel
    assert form_b_by_id["ai_use_policy"].content == next(
        material.content for material in baseline_pack.materials if material.id == "ai_use_policy"
    )
    for baseline_material in baseline_pack.materials:
        sibling_material = form_b_by_id[baseline_material.id]
        if baseline_material.id != "ai_use_policy":
            assert sibling_material.content != baseline_material.content
            assert "Near-transfer Form B synthetic record" in sibling_material.content
        assert sibling_material.metadata["near_transfer_form"] is True
    # Both attempts follow the family's material formats (H34): Markdown sources, Form B copies
    # and the new transfer brief are stamped source_html_v1; the AI-use policy and data stay as written.
    assert family["flow_config"]["material_formats"] == "html_v1"
    for pack in (baseline_pack, form_b_pack):
        formats = {material.id: material.metadata.get("content_mode") for material in pack.materials
                   if material.metadata.get("candidate_visible") is True}
        assert formats.pop("ai_use_policy") is None and formats
        assert all(mode == "source_html_v1" for material_id, mode in formats.items()
                   if not material_id.endswith("_csv")), formats
        for material in pack.materials:
            if material.metadata.get("content_mode") == "source_html_v1":
                check_source_stamp(material.content, material.metadata)
    assert form_b_by_id["generated_transfer_brief_2"].metadata["content_mode"] == "source_html_v1"
    baseline_failures = next(
        material
        for material in baseline_pack.materials
        if material.id == "known_failure_cases"
    )
    form_b_failures = form_b_by_id["known_failure_cases"]
    assert len(form_b_failures.metadata["failure_cases"]) == len(
        baseline_failures.metadata["failure_cases"]
    )

    stored_family = case_repository.get_task_family(UUID(family["id"]))
    assert stored_family is not None
    fallback_attempts = [
        stored_family.flow_config.attempts[0].model_copy(
            update={"source_pack_id": None}
        ),
        stored_family.flow_config.attempts[1],
    ]
    case_repository.save_task_family(
        stored_family.model_copy(
            update={
                "flow_config": stored_family.flow_config.model_copy(
                    update={"attempts": fallback_attempts}
                )
            }
        )
    )

    _curate_and_approve_pack(
        client,
        admin_headers,
        flow["attempts"][1]["source_pack_id"],
    )

    reviewed = client.post(
        f"/v1/task-families/{family['id']}/review",
        headers=reviewer_headers,
        json={
            "decision": "approve",
            "review_note": "Named curator approved both generated forms.",
        },
    )
    assert reviewed.status_code == 200, reviewed.text

    blocked = publish_bound(
        client, family['id'],
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert blocked.status_code == 409, blocked.text
    assert flow["attempts"][0]["source_pack_id"] in blocked.json()["detail"]
    assert "status is draft" in blocked.json()["detail"]

    _curate_and_approve_pack(
        client,
        admin_headers,
        flow["attempts"][0]["source_pack_id"],
    )
    published = publish_bound(
        client, family['id'],
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert published.status_code == 200, published.text

    created = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": family["id"],
            "candidate_id": "candidate_1",
            "attempt_key": "attempt_2",
        },
    )
    assert created.status_code == 201, created.text
    session = session_repository.get_session(UUID(created.json()["id"]))
    assert session is not None
    assert session.instrument_snapshot["attempt"] == {
        "key": "attempt_2",
        "index": 2,
        "pack_variant": "form_b",
        "rubric_behavior": "baseline",
    }
    assert (
        session.instrument_snapshot["pack"]["id"]
        == flow["attempts"][1]["source_pack_id"]
    )
