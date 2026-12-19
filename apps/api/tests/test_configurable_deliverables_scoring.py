"""L547: deliverable kinds, publication and import refusals, and the score job with three deliverables."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.events import EventLogModel
from app.models.workspace import CandidateWorkspaceArtifactModel, CandidateWorkspaceArtifactRevisionModel
from app.repositories.runtime import session_repository, source_pack_repository
from app.services import score_job
from app.services.data_pack_validation import DataPackValidationError, validate_data_pack
from test_authored_manifest_generation import _TestPipelineClient
from test_score_results_columns import running_job
from test_steps_records import NOW
from test_steps_score_job import _served, card_answer, steps  # noqa: F401

DECK_SMOKE = Path(__file__).resolve().parents[3] / 'examples/assessments/mint-manifests/deck-smoke'


def _deck_smoke_with_team_email(tmp_path, roles):
    """The deck-smoke bundle with a second email deliverable, team_email, under the given roles."""
    bundle = tmp_path / 'deck-smoke'
    shutil.copytree(DECK_SMOKE, bundle)
    templates = bundle / 'materials/attempt_1/templates'
    shutil.copy(templates / 'decision_email.md', templates / 'team_email.md')
    (templates / 'team_email.md.metadata.yaml').write_text((templates / 'decision_email.md.metadata.yaml').read_text()
                                                           .replace('decision_email', 'team_email'))
    manifest = yaml.safe_load((bundle / 'manifest.yaml').read_text())
    manifest['flow_config']['deliverable_roles'] = roles
    manifest['flow_config']['deliverable_labels']['team_email'] = 'team email'
    (bundle / 'manifest.yaml').write_text(yaml.safe_dump(manifest, sort_keys=False))
    return bundle / 'manifest.yaml'


def _seed(client, admin_headers, operator_headers, manifest):
    from scripts.seed_bundles import seed_bundle

    return seed_bundle(_TestPipelineClient(client, operator_headers), manifest, 'tenant_a',
                       admin=_TestPipelineClient(client, admin_headers))['task_family_id']


def test_a_deck_primary_and_a_document_under_a_non_email_role_keep_their_kinds(client):
    """L547: a deck primary and a document with the role briefing_note pass and freeze as deck and document."""
    from helpers import create_two_attempt_candidate_workspace_family
    from html_format_helpers import canonical_template
    from app.content.output_slots import output_deliverable_profiles
    from app.schemas.task_families import TaskFamilyFlowConfig
    from app.services.feedback_labels import feedback_labels_from_snapshot
    from app.services.instrument_snapshot import build_instrument_snapshot

    kinds = {'action_plan': 'deck', 'stakeholder_note': 'document'}
    family = create_two_attempt_candidate_workspace_family()
    for attempt in family.flow_config.attempts:
        pack = source_pack_repository.get_pack(attempt.source_pack_id)
        for material in pack.materials:
            slot = material.metadata.get('deliverable')
            if slot in kinds:
                material.content = canonical_template(kinds[slot])
                material.metadata.update(content_mode='output_html_v1', artifact_type='html', path=f'outputs/{slot}.html')
        source_pack_repository.save_pack(pack)
    flow = family.flow_config.model_dump(mode='json')
    family.flow_config = TaskFamilyFlowConfig.model_validate({
        **flow, 'attempts': [{**attempt, 'company': 'Example'} for attempt in flow['attempts']],
        'deliverable_roles': {'action_plan': 'primary', 'stakeholder_note': 'briefing_note'},
        'deliverable_labels': {'action_plan': 'pitch deck', 'stakeholder_note': 'briefing note'},
        'primary_source_label': 'request email'})

    assert len(validate_data_pack(family, tenant_id='tenant_a')) == 2
    snapshot = build_instrument_snapshot(family, tenant_id='tenant_a')
    assert output_deliverable_profiles(snapshot) == kinds
    assert feedback_labels_from_snapshot(snapshot) == {
        'primary_label': 'pitch deck', 'briefing_note_label': 'briefing note', 'primary_source_label': 'request email'}


def test_two_emails_under_non_email_role_ids_seed_as_emails(client, admin_headers, operator_headers, tmp_path):
    """L547: email profiles and scoring text stay independent of their deliverable roles."""
    from uuid import UUID
    from aiw_scoring.packets import content_lines
    from app.content.output_slots import output_deliverable_profiles
    from app.core.output_html import parse_output
    from app.services.candidate_workspace import workspace_service

    family_id = _seed(client, admin_headers, operator_headers, _deck_smoke_with_team_email(tmp_path, {
        'workforce_plan': 'primary', 'decision_email': 'decision_note', 'team_email': 'team_note'}))
    session = client.post('/v1/sessions', headers=admin_headers, json={
        'task_family_id': family_id, 'candidate_id': 'candidate_1',
        'policy': {'workspace_runtime': 'candidate_workspace', 'raw_content_opt_in': False}})
    assert session.status_code == 201, session.text
    snapshot = session_repository.get_session(UUID(session.json()['id'])).instrument_snapshot
    assert output_deliverable_profiles(snapshot) == {
        'workforce_plan': 'deck', 'decision_email': 'email', 'team_email': 'email'}
    assert snapshot['flow_config']['deliverable_roles'] == {
        'workforce_plan': 'primary', 'decision_email': 'decision_note', 'team_email': 'team_note'}
    emails = {artifact['title']: artifact['latest_revision']
              for artifact in workspace_service.list_artifacts(session.json()['id'])
              if artifact['latest_revision']['metadata'].get('material_id') in (
                  'decision_email_template', 'team_email_template')}
    assert sorted(emails) == ['templates/decision_email.md', 'templates/team_email.md']
    for revision in emails.values():
        assert parse_output(revision['content']).get('data-profile') == 'email'
        packet_text = '\n'.join(content_lines(revision['content'], revision['metadata']))
        assert 'To: HR and Finance leadership' in packet_text
        assert 'Subject: Q3 workforce decisions' in packet_text
        assert 'I recommend approving 14 Operations backfills and the $180K retention payment.' in packet_text


def test_an_unmapped_third_deliverable_is_named_at_import_and_publication(client, admin_headers, operator_headers,
                                                                          tmp_path):
    """The role check runs before the unit check, whose refusal names no slot (L535)."""
    roles = {'workforce_plan': 'primary', 'decision_email': 'email'}
    detail = 'flow_config_deliverable_roles_mismatch:attempt_1:unmapped:team_email'
    with pytest.raises(RuntimeError, match=detail):
        _seed(client, admin_headers, operator_headers, _deck_smoke_with_team_email(tmp_path / 'import', roles))
    from uuid import UUID

    from app.repositories.runtime import case_repository

    family = case_repository.get_task_family(UUID(_seed(client, admin_headers, operator_headers, _deck_smoke_with_team_email(tmp_path / 'valid', {
            **roles, 'team_email': 'team_note'}))))
    pack = source_pack_repository.get_pack(family.flow_config.attempts[0].source_pack_id)
    note = next(material for material in pack.materials if material.metadata.get('deliverable') == 'team_email')
    note.metadata['deliverable'] = 'unmapped_note'
    source_pack_repository.save_pack(pack)
    with pytest.raises(DataPackValidationError, match=f'^{detail.replace("team_email", "unmapped_note")}$'):
        validate_data_pack(family, tenant_id='tenant_a', catalog_quotes=True)


def test_a_three_deliverable_task_scores_and_names_each_file(steps, monkeypatch):  # noqa: F811
    """The steps_v1 score job on a Task 1 with three submitted files under non-email roles (L547)."""
    import test_steps_score_job as job_tests

    monkeypatch.setattr(job_tests, 'FLOW', {**job_tests.FLOW, 'deliverable_roles': {
        'plan': 'primary', 'welcome': 'welcome_email', 'note': 'leader_note'}, 'deliverable_labels': {
        'plan': 'plan', 'welcome': 'welcome email', 'note': 'note to the leader'}})
    pair = steps()
    sid = str(pair['t1'])
    with SessionLocal.begin() as db:
        submitted = db.scalars(select(EventLogModel).where(
            EventLogModel.session_id == sid, EventLogModel.event_type == 'session_submitted')).one()
        finals = list(submitted.payload['workspace_deliverables'])
        for slot in ('welcome', 'note'):
            revision_id = str(uuid4())
            artifact = CandidateWorkspaceArtifactModel(
                artifact_id=str(uuid4()), tenant_id='tenant_a', session_id=sid, artifact_type='text',
                title=f'{slot}.md', status='draft', created_by_actor='system', created_at=NOW)
            db.add(artifact)
            db.flush()
            db.add(CandidateWorkspaceArtifactRevisionModel(
                revision_id=revision_id, tenant_id='tenant_a', session_id=sid,
                artifact_id=artifact.artifact_id, revision_number=1, content=f'Synthetic {slot} text.',
                content_hash='hash', metadata_json={}, created_by_actor='system', creation_reason='system_seed',
                created_at=NOW))
            finals.append({'deliverable_key': slot, 'artifact_id': artifact.artifact_id,
                           'revision_id': revision_id})
        submitted.payload = {**submitted.payload, 'workspace_deliverables': finals}
    bodies = []
    monkeypatch.setitem(steps.answers, 'steps_cards', lambda body: bodies.append(body) or card_answer(body))
    score_job._handle_score_session(running_job(session_repository.get_session(pair['t1'])))
    assert _served(pair['t1'])[1]['debrief']['card_check'] == {'status': 'ok'}
    user = json.loads(bodies[0])['messages'][1]['content']
    data = json.loads(user.split('\n## Evidence\n', 1)[1].rsplit('\n## Task\n', 1)[0])
    assert [row['name'] for row in data['final_files']] == ['the plan', 'the welcome email', 'the note to the leader']
    assert data['feedback_labels'] == {'primary_label': 'plan', 'welcome_email_label': 'welcome email',
                                       'leader_note_label': 'note to the leader',
                                       'primary_source_label': 'request email'}
