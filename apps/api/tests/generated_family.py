"""The intake-drafted family of the generator intake tests, curated and published.

The family publishes with the scoring unit of its materials: publish_bound gives the curated pack the two
deliverable templates and the binding that the unit checks need (family_unit.attach_unit).
"""

import json

from app.services.jobs import process_jobs_until_empty
from bound_family import publish_bound
from helpers import valid_publish_payload
from test_authored_manifest_generation import _authored_content



def authored_draft(
    data_file: str = "queue_snapshot.csv", policy_file: str = "refund_policy.md",
    *, attempt_keys: tuple[str, ...] = ("attempt_1",),
) -> dict:
    """The draft-task-family body: five authored variants, which name the two files, and the framework rubric."""
    content = json.dumps(_authored_content(attempt_keys)).replace("queue.csv", data_file).replace("policy.md", policy_file)
    return {"variant_count": 5, "generation_mode": "authored", "authored_content": json.loads(content)}


AUTHORED_DRAFT = authored_draft()


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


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


def _curate_generated_source_pack(client, admin_headers, source_pack_id: str) -> None:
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
    assert updated.json()["status"] == "draft"

    approved = client.post(
        f"/v1/source-packs/{source_pack_id}/approve",
        headers=admin_headers,
        json={"review_note": "Human curator replaced generated placeholders."},
    )
    assert approved.status_code == 200
    assert approved.json()["approved_by"] == "admin_1"


def _published_generated_family(client, admin_headers, reviewer_headers, *, idempotency_key: str) -> dict:
    intake = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload())
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": idempotency_key},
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

    published = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert published.status_code == 200
    assert published.json()["status"] == "published"
    return published.json()
