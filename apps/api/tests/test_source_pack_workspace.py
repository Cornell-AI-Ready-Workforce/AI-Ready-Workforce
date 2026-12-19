from pathlib import Path
from uuid import UUID

import pytest

from helpers import create_candidate_workspace_family

from app.services.candidate_workspace import workspace_service
from app.core.deck_html import canonicalize_deck
from app.repositories.runtime import (
    case_repository,
    session_repository,
    source_pack_repository,
)
from app.services.source_pack_workspace import (
    frozen_instrument_workspace_seed_plan,
    seed_generated_source_pack_workspace,
)


def _create_cowork_session(client, admin_headers, task_family_id: str):
    return client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {
                "raw_content_opt_in": False,
                "workspace_runtime": "candidate_workspace",
            },
        },
    )


def _family_with_deck(*, artifact_type='html', script=False, candidate_visible=True):
    family = create_candidate_workspace_family()
    case = case_repository.case_for_task_family(family.id)
    pack = source_pack_repository.get_pack(case.source_pack_id)
    source = (Path(__file__).resolve().parents[1] / 'fixtures/deck_v1/sample.html').read_bytes()
    content = canonicalize_deck(source).decode('utf-8')
    if script:
        content = content.replace('</body>', '<script>bad</script></body>')
    materials = [material.model_copy(update={
        'content': content,
        'metadata': {**material.metadata, 'artifact_type': artifact_type,
                     'content_mode': 'deck_html_v1', 'presentation_type': 'document',
                     'candidate_visible': candidate_visible},
    }) if material.id == 'action_plan' else material for material in pack.materials]
    source_pack_repository.save_pack(pack.model_copy(update={'materials': materials}))
    return family, content


def test_create_session_seeds_deck_as_html_string_and_preserves_mode(client, admin_headers):
    family, content = _family_with_deck()
    response = _create_cowork_session(client, admin_headers, str(family.id))
    assert response.status_code == 201, response.text
    artifacts = workspace_service.list_artifacts(response.json()['id'])
    deck = next(item for item in artifacts if item['latest_revision']['metadata']['material_id'] == 'action_plan')
    from app.projections.scoring_input import candidate_capability_manifest
    session = session_repository.get_session(response.json()['id'])
    manifest = candidate_capability_manifest(
        session.instrument_snapshot, workspace_runtime='candidate_workspace',
        direct_edit_capability_version='1.0',
    )
    capability = next(row for row in manifest['artifacts'] if row['artifact_type'] == 'html')
    assert capability['content_mode'] == 'full'
    assert capability['edit_mechanisms'] == ['change_set', 'direct_edit']
    assert deck['artifact_type'] == 'html'
    assert deck['latest_revision']['content'] == content
    assert deck['latest_revision']['metadata']['content_mode'] == 'deck_html_v1'


@pytest.mark.parametrize(('artifact_type', 'script', 'rule'), [
    ('document', False, 'deck_artifact_type'),
    ('html', True, 'forbidden_element'),
])
def test_create_session_rejects_invalid_deck_pack(client, admin_headers, artifact_type, script, rule):
    family, _ = _family_with_deck(artifact_type=artifact_type, script=script)
    response = _create_cowork_session(client, admin_headers, str(family.id))
    assert response.status_code == 409, response.text
    assert rule in response.json()['detail']


def test_create_session_seeds_drafts_as_active_and_sources_as_read_only(
    client,
    admin_headers,
    candidate_headers,
):
    family = create_candidate_workspace_family()
    case = case_repository.case_for_task_family(family.id)
    source_pack = source_pack_repository.get_pack(case.source_pack_id)
    source_pack_repository.save_pack(
        source_pack.model_copy(
            update={
                "materials": [
                    material.model_copy(
                        update={
                            "metadata": {
                                **material.metadata,
                                "content_mode": "full",
                            }
                        }
                    )
                    if material.metadata.get("candidate_visible") is True
                    else material
                    for material in source_pack.materials
                ]
            }
        )
    )
    session = _create_cowork_session(client, admin_headers, str(family.id))
    assert session.status_code == 201, session.text

    response = client.get(
        f"/v1/sessions/{session.json()['id']}/workspace/artifacts",
        headers=candidate_headers,
    )

    assert response.status_code == 200
    artifacts = {
        item["latest_revision"]["metadata"]["material_id"]: item
        for item in response.json()["items"]
    }
    assert artifacts["action_plan"]["status"] == "active"
    assert (
        artifacts["action_plan"]["latest_revision"]["created_by_actor"]
        == "assistant"
    )
    assert artifacts["stakeholder_note"]["status"] == "active"
    assert (
        artifacts["stakeholder_note"]["latest_revision"]["created_by_actor"]
        == "assistant"
    )
    assert artifacts["source_evidence"]["status"] == "source"
    assert (
        artifacts["source_evidence"]["latest_revision"]["created_by_actor"]
        == "system"
    )
    assert all(
        artifacts[material_id]["latest_revision"]["metadata"]["content_mode"]
        == "full"
        for material_id in ("action_plan", "stakeholder_note", "source_evidence")
    )


def test_create_session_autolinks_seeded_deliverables_once_on_resume(
    client,
    admin_headers,
    candidate_headers,
):
    family = create_candidate_workspace_family()
    session = _create_cowork_session(client, admin_headers, str(family.id))
    assert session.status_code == 201, session.text
    session_id = session.json()["id"]

    artifacts_response = client.get(
        f"/v1/sessions/{session_id}/workspace/artifacts",
        headers=candidate_headers,
    )
    progress_response = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )
    assert artifacts_response.status_code == 200, artifacts_response.text
    assert progress_response.status_code == 200, progress_response.text
    artifacts_by_material = {
        item["latest_revision"]["metadata"]["material_id"]: item
        for item in artifacts_response.json()["items"]
    }
    deliverables = progress_response.json()["deliverables"]
    assert [row["selected_artifact_id"] for row in deliverables] == [
        artifacts_by_material["action_plan"]["artifact_id"],
        artifacts_by_material["stakeholder_note"]["artifact_id"],
    ]
    selection_events = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "workspace_deliverable_selection_changed"
    ]
    assert [event["actor"] for event in selection_events] == ["system", "system"]
    assert [event["producer"] for event in selection_events] == [
        "candidate_workspace_system",
        "candidate_workspace_system",
    ]
    assert [event["payload"] for event in selection_events] == [
        {
            "actor_type": "system",
            "deliverable_key": "action_plan",
            "artifact_id": artifacts_by_material["action_plan"]["artifact_id"],
            "artifact_revision_id": artifacts_by_material["action_plan"][
                "latest_revision_id"
            ],
        },
        {
            "actor_type": "system",
            "deliverable_key": "stakeholder_note",
            "artifact_id": artifacts_by_material["stakeholder_note"]["artifact_id"],
            "artifact_revision_id": artifacts_by_material["stakeholder_note"][
                "latest_revision_id"
            ],
        },
    ]

    persisted = session_repository.get_session(UUID(session_id))
    assert persisted is not None
    seed_plan = frozen_instrument_workspace_seed_plan(
        persisted.instrument_snapshot,
        tenant_id=persisted.tenant_id,
    )
    seed_generated_source_pack_workspace(session_id, seed_plan)

    resumed_selection_events = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "workspace_deliverable_selection_changed"
    ]
    assert resumed_selection_events == selection_events


def test_workspace_api_exposes_extra_editable_artifact_for_selection_ambiguity(
    client,
    admin_headers,
    candidate_headers,
):
    family = create_candidate_workspace_family()
    session = _create_cowork_session(client, admin_headers, str(family.id))
    assert session.status_code == 201, session.text
    session_id = session.json()["id"]
    extra = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="md",
        title="candidate-requested-note.md",
        content="Candidate-requested alternative.",
        created_by_actor="assistant",
        metadata={"path": "candidate-requested-note.md"},
        status="active",
    )

    artifacts_response = client.get(
        f"/v1/sessions/{session_id}/workspace/artifacts",
        headers=candidate_headers,
    )
    progress_response = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )
    assert artifacts_response.status_code == 200, artifacts_response.text
    assert progress_response.status_code == 200, progress_response.text
    editable_artifacts = [
        item
        for item in artifacts_response.json()["items"]
        if item["status"] in {"active", "candidate_owned"}
    ]
    deliverables = progress_response.json()["deliverables"]
    assert len(editable_artifacts) == len(deliverables) + 1
    assert extra["artifact_id"] in {
        artifact["artifact_id"] for artifact in editable_artifacts
    }
    assert all(row["selected_artifact_id"] for row in deliverables)
    assert all(
        extra["artifact_id"] in row["eligible_artifact_ids"]
        for row in deliverables
    )

    selected = client.put(
        f"/v1/sessions/{session_id}/workspace/deliverables/action_plan/selection",
        headers=candidate_headers,
        json={"artifact_id": extra["artifact_id"]},
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["selected_artifact_id"] == extra["artifact_id"]


def test_create_session_rejects_candidate_deliverable_without_ai_draft(
    client,
    admin_headers,
):
    family = create_candidate_workspace_family()
    case = case_repository.case_for_task_family(family.id)
    source_pack = source_pack_repository.get_pack(case.source_pack_id)
    materials = []
    for material in source_pack.materials:
        if material.id == "action_plan":
            metadata = dict(material.metadata)
            metadata.pop("ai_draft")
            material = material.model_copy(update={"metadata": metadata})
        materials.append(material)
    source_pack_repository.save_pack(
        source_pack.model_copy(update={"materials": materials})
    )

    response = _create_cowork_session(client, admin_headers, str(family.id))

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "source_pack_deliverable_ai_draft_required:"
        "attempt_1:action_plan"
    )






def test_source_pack_patch_refuses_legacy_deck_and_preserves_pack(client, admin_headers):
    family, content = _family_with_deck()
    case_repository.save_task_family(family.model_copy(update={'status': 'draft'}))
    case = case_repository.case_for_task_family(family.id)
    pack = source_pack_repository.get_pack(case.source_pack_id)
    materials = [m.model_dump(mode='json') for m in pack.materials]
    deck = next(m for m in materials if m['id'] == 'action_plan')
    deck['content'] = content.replace('data-id="s1"', "data-id='s1'")
    response = client.patch(f'/v1/source-packs/{pack.id}', headers=admin_headers,
                            json={'materials': materials})
    assert response.status_code == 422, response.text
    assert 'format_retired:' in response.json()['detail']
    saved = source_pack_repository.get_pack(pack.id)
    assert next(m.content for m in saved.materials if m.id == 'action_plan') == content


@pytest.mark.parametrize("legacy_deck", [False, True])
def test_publish_refuses_preexisting_draft_with_retired_materials(client, admin_headers, legacy_deck):
    from family_unit import attach_unit
    from helpers import valid_publish_payload

    if legacy_deck:
        family, _ = _family_with_deck()
    else:
        family = create_candidate_workspace_family()
        case = case_repository.case_for_task_family(family.id)
        pack = source_pack_repository.get_pack(case.source_pack_id)
        source = next(material for material in pack.materials if material.id == "source_evidence")
        source.metadata["presentation_type"] = "document"
        source_pack_repository.save_pack(pack)
    case_repository.save_task_family(family.model_copy(update={"status": "approved"}))
    attach_unit(family.id)
    report = client.post(f"/v1/task-families/{family.id}/data-pack/validate", headers=admin_headers).json()
    assert not report["valid"] and "format_retired:" in report["error"]
    response = client.post(f"/v1/task-families/{family.id}/publish", headers=admin_headers, json=valid_publish_payload())
    assert response.status_code == 409, response.text
    assert "format_retired:" in response.json()["detail"]
    assert case_repository.get_task_family(family.id).status == "approved"


def test_source_pack_deprecate_does_not_validate_old_deck(client, admin_headers):
    family, content = _family_with_deck(script=True)
    case_repository.save_task_family(family.model_copy(update={'status': 'draft'}))
    case = case_repository.case_for_task_family(family.id)
    response = client.post(f'/v1/source-packs/{case.source_pack_id}/deprecate', headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'deprecated'
    saved = source_pack_repository.get_pack(case.source_pack_id)
    assert next(m.content for m in saved.materials if m.id == 'action_plan') == content


def test_session_refuses_noncanonical_deck_pack(client, admin_headers):
    family, content = _family_with_deck()
    case = case_repository.case_for_task_family(family.id)
    pack = source_pack_repository.get_pack(case.source_pack_id)
    materials = [m.model_copy(update={'content': content.replace('data-id="s1"', "data-id='s1'")})
                 if m.id == 'action_plan' else m for m in pack.materials]
    source_pack_repository.save_pack(pack.model_copy(update={'materials': materials}))
    response = _create_cowork_session(client, admin_headers, str(family.id))
    assert response.status_code == 409, response.text
    assert 'not_canonical' in response.json()['detail']
