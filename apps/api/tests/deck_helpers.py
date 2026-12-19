"""Stored deck_html_v1 session shared by prompt and turn integration tests."""

from uuid import UUID

from app.core.deck_html import canonicalize_deck
from app.repositories.runtime import case_repository, source_pack_repository

from test_authored_manifest_generation import ROOT, _load_script, _TestPipelineClient


def create_deck_smoke_session(client, admin_headers):
    source = ROOT / 'examples/assessments/mint-manifests/deck-smoke'
    # The authored-manifest import stores no scoring unit, so the pipeline double stores the folder's own.
    pipeline = _TestPipelineClient(client, admin_headers, unit=source)
    imported = _load_script('import_authored_assessment').import_authored_assessment(
        manifest_path=source / 'manifest.yaml', client=pipeline, poll_deadline_seconds=30,
        poll_interval=0.01, idempotency_suffix=None, review_note='Deck scoring test.',
    )
    family_id = imported['task_family_id']
    _load_script('publish_family').publish_family(
        family_id=family_id, manifest_path=source / 'manifest.yaml', template_path=None, client=pipeline,
    )
    # Recreate a published pack from before deck_html_v1 authoring was retired.
    family = case_repository.get_task_family(UUID(family_id))
    pack = source_pack_repository.get_pack(family.flow_config.attempts[0].source_pack_id)
    deck = next(material for material in pack.materials if material.metadata.get('deliverable') == 'workforce_plan')
    deck.content = canonicalize_deck((ROOT / 'apps/api/fixtures/deck_v1/sample.html').read_bytes()).decode()
    deck.metadata['content_mode'] = 'deck_html_v1'
    source_pack_repository.save_pack(pack)
    session = client.post('/v1/sessions', headers=admin_headers, json={
        'task_family_id': family_id, 'candidate_id': 'candidate_1',
        'policy': {'workspace_runtime': 'candidate_workspace', 'raw_content_opt_in': True,
                   'assistant_mode': 'assessment_ai_assisted'},
    })
    assert session.status_code == 201, session.text
    return session.json()['id']
