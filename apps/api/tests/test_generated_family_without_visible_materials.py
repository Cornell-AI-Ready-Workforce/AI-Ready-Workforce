"""A published generated family whose curated pack has no candidate-visible material."""

from __future__ import annotations

from uuid import UUID

from app.repositories.runtime import case_repository
from family_unit import attach_unit
from test_generator_intake_to_draft import _intake_payload, _job_result


def _published_generated_family_without_candidate_visible_materials(
    client,
    admin_headers,
    reviewer_headers,
    *,
    idempotency_key: str,
) -> dict:
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": idempotency_key},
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

    fetched = client.get(f"/v1/source-packs/{source_pack_id}", headers=admin_headers)
    assert fetched.status_code == 200
    materials = []
    for material in fetched.json()["materials"]:
        metadata = dict(material.get("metadata") or {})
        metadata.pop("is_placeholder", None)
        # A reviewer-only material holding curated text is no longer an HTML source (H34 converted it).
        metadata.pop("content_mode", None)
        metadata["candidate_visible"] = False
        materials.append(
            {
                **material,
                "content": f"Curated grounding material for {material['title']}.",
                "metadata": metadata,
            }
        )
    updated = client.patch(
        f"/v1/source-packs/{source_pack_id}",
        headers=admin_headers,
        json={"materials": materials},
    )
    assert updated.status_code == 200
    approved = client.post(
        f"/v1/source-packs/{source_pack_id}/approve",
        headers=admin_headers,
        json={"review_note": "Human curator approved a broken no-visible-materials pack."},
    )
    assert approved.status_code == 200

    # Publication refuses a family with no candidate-visible material: its scoring unit needs visible sources and
    # deliverable slots. So the family is stored published, with the unit of its materials.
    attach_unit(task_family_id, roles=False)
    family = case_repository.get_task_family(UUID(task_family_id))
    case_repository.save_task_family(family.model_copy(update={"status": "published"}))
    return {"id": task_family_id}


def test_published_generated_family_without_candidate_visible_materials_allows_default_runtime_session_launch(
    client, admin_headers, reviewer_headers, candidate_headers
):
    task_family = _published_generated_family_without_candidate_visible_materials(
        client,
        admin_headers,
        reviewer_headers,
        idempotency_key="ws6-intake-draft-zero-visible-default-runtime",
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


def test_published_generated_family_without_candidate_visible_materials_fails_session_launch(
    client, admin_headers, reviewer_headers
):
    task_family = _published_generated_family_without_candidate_visible_materials(
        client,
        admin_headers,
        reviewer_headers,
        idempotency_key="ws6-intake-draft-zero-visible",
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

    assert session.status_code == 409
    assert "candidate-visible source-pack material" in session.json()["detail"].lower()
