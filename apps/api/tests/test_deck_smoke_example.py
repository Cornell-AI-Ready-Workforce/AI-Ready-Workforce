"""The public deck-smoke sample imports into the library, is assigned, and seeds an authored deck.

It moved from test_authored_manifest_generation.py, which may not grow (file_size_baseline.json).
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from app.repositories.runtime import source_pack_repository
from scripts.seed_bundles import seed_bundle
from test_authored_manifest_generation import _TestPipelineClient

ROOT = Path(__file__).resolve().parents[3]


def test_public_deck_smoke_imports_authored_assessment(
    client, admin_headers, operator_headers, candidate_headers, monkeypatch, tmp_path,
):
    from app.services import generation
    from app.core.output_html import canonicalize_output, parse_output
    from app.core.output_html_text import extract_output_text
    from app.services.source_pack_workspace import workspace_content_for_material

    def no_provider(**_kwargs):
        raise AssertionError('authored deck import must not call a model')

    monkeypatch.setattr(generation, 'get_codesign_provider', no_provider)
    import shutil
    example = ROOT / 'examples/assessments/mint-manifests/deck-smoke'
    authored = tmp_path / 'deck-smoke'
    shutil.copytree(example, authored)
    manifest_path = authored / 'manifest.yaml'
    source_path = authored / 'materials/attempt_1/templates/workforce_plan.html'
    source_path.write_text(source_path.read_text().replace('data-id="s1"', "data-id='s1'"))
    canonical_source = canonicalize_output(source_path.read_bytes()).decode()
    assert canonical_source != source_path.read_text()
    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    family_id = seed_bundle(operator, manifest_path, 'tenant_a', admin=admin)['task_family_id']
    family = client.get(f'/v1/task-families/{family_id}', headers=admin_headers).json()
    assert family['status'] == 'published'
    pack = source_pack_repository.get_pack(family['flow_config']['attempts'][0]['source_pack_id'])
    deliverables = [material for material in pack.materials if material.metadata.get('deliverable')]
    assert len(deliverables) == 2
    deck = next(material for material in deliverables if material.metadata.get('deliverable') == 'workforce_plan')
    assert deck.metadata['artifact_type'] == 'html'
    assert deck.metadata['content_mode'] == 'output_html_v1'
    assert deck.content == canonical_source
    assert parse_output(deck.content).get('data-profile') == 'deck'
    email = next(material for material in deliverables if material.metadata.get('deliverable') == 'decision_email')
    email_content = workspace_content_for_material(email)
    email_text = extract_output_text(parse_output(email_content))
    assert email_text['profile'] == 'email'
    assert {field['name']: field['text'] for field in email_text['fields']} == {
        'from': '', 'to': 'HR and Finance leadership', 'cc': '', 'bcc': '', 'subject': 'Q3 workforce decisions'}
    from app.services.candidate_workspace import workspace_service
    session = client.post('/v1/sessions', headers=admin_headers, json={
        'task_family_id': family_id, 'candidate_id': 'candidate_1',
        'policy': {'workspace_runtime': 'candidate_workspace', 'raw_content_opt_in': False,
                   'direct_edit_capability_version': '1.0'},
    })
    assert session.status_code == 201, session.text
    from app.repositories.runtime import session_repository

    snapshot = session_repository.get_session(UUID(session.json()['id'])).instrument_snapshot
    assert snapshot['flow_config']['deliverable_roles'] == {'workforce_plan': 'primary', 'decision_email': 'email'}
    session_id = session.json()['id']
    artifacts = {row['latest_revision']['metadata']['path']: row for row in workspace_service.list_artifacts(session_id)}
    seeded_email = artifacts['templates/decision_email.md']['latest_revision']['content']
    assert seeded_email == email_content
    assert extract_output_text(parse_output(seeded_email)) == email_text
    assert any(material.metadata.get('candidate_visible') is False for material in pack.materials)
    plan = artifacts['templates/workforce_plan.html']
    assert plan['latest_revision']['content'] == canonical_source
    saved = client.post(f"/v1/sessions/{session_id}/workspace/artifacts/{plan['artifact_id']}/revisions",
                        headers=candidate_headers, json={
                            'schema_version': 'output_transaction_v1', 'base_revision_id': plan['latest_revision_id'],
                            'ops': [{'kind': 'set_text', 'id': 's1-title', 'expected_text': 'Q3 workforce plan',
                                     'html': 'Updated plan'}]})
    assert saved.status_code == 201, saved.text
    revised = workspace_service.get_artifact(plan['artifact_id'])['latest_revision']
    assert revised['format'] == 'output_html_v1'
    assert '<h1 data-id="s1-title">Updated plan</h1>' in revised['content']
