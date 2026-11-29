"""Unassigned instruments never acquire unrelated library provenance."""
import io
import json
from types import SimpleNamespace
from uuid import UUID
from zipfile import ZipFile
import pytest
from app.core.principal_context import PrincipalContext, with_principal
from app.services.research_exports import build_raw_research_export, build_derived_research_export
from test_ws19_research_exports import _seed_attempt_pair
from test_scenario_adopt import adopt_target as adopt_target, bundle_library as bundle_library


def test_export_helpers_require_explicit_provenance():
    from app.services.research_export_provenance import family_version_fields
    from app.services.research_exports import _raw_scope_records
    with pytest.raises(TypeError, match='provenance'):
        family_version_fields(SimpleNamespace(task_family_id='unassigned', instrument_snapshot={}))
    with pytest.raises(TypeError, match='provenance'):
        _raw_scope_records(participants=[], sessions=[])


def test_unassigned_families_export_null_library_fields(client, admin_headers):
    run, _ = _seed_attempt_pair(client, admin_headers, session_count=1)
    keys = ('library_scenario_id', 'library_scenario_slug', 'library_version')
    with with_principal(PrincipalContext(tenant_id='tenant_a', user_id='export-probe', actor_type='staff')):
        with build_raw_research_export(run_id=UUID(run['id']), tenant_id='tenant_a') as body:
            with ZipFile(body) as archive:
                sessions = [json.loads(line) for line in archive.read('records/sessions.jsonl').splitlines()]
                assert sessions and all({key: row[key] for key in keys} == dict.fromkeys(keys) for row in sessions)
                manifest = json.loads(archive.read('manifest.json'))
                assert all({key: row[key] for key in keys} == dict.fromkeys(keys) for row in manifest['sessions'])
        with ZipFile(io.BytesIO(build_derived_research_export(run_id=UUID(run['id']), tenant_id='tenant_a'))) as archive:
            for name in ('participant_context', 'cross_attempt_links'):
                rows = [json.loads(line) for line in archive.read(f'records/{name}.jsonl').splitlines()]
                assert rows and all({key: row[key] for key in keys} == dict.fromkeys(keys) for row in rows)


def test_scorer_packet_loads_library_provenance_without_an_export(client, operator_headers, adopt_target):
    from app.db.session import SessionLocal
    from app.services.assessment_runs_lifecycle import create_assessment_participant
    from app.services.research_exports import packet_session_records
    path, target = adopt_target
    tenant = target['tenant_id']
    body = {'task_family_id': target['task_family_id'], 'run_id': target['run_id']}
    adopted = client.post(path, headers=operator_headers, json=body)
    assert adopted.status_code == 200, adopted.text
    with with_principal(PrincipalContext(tenant_id=tenant, user_id='packet-probe', actor_type='operator')):
        participant = create_assessment_participant(tenant_id=tenant, run_id=UUID(target['run_id']),
            participant_label='Packet', participant_email='packet@example.invalid')
    launched = client.post('/v1/assessment-launch', json={'token': participant.start_url.split('token=', 1)[1]})
    assert launched.status_code == 201, launched.text
    with with_principal(PrincipalContext(tenant_id=tenant, user_id='packet-probe', actor_type='operator')), SessionLocal() as db:
        rows = packet_session_records(db, tenant_id=tenant, session_ids=[launched.json()['session_id']], report_session_ids=[])
    session = rows['sessions'][0]
    assert {key: session[key] for key in ('library_scenario_id', 'library_scenario_slug', 'library_version')} == {
        'library_scenario_id': adopted.json()['scenario_id'], 'library_scenario_slug': 'bundle-smoke', 'library_version': 1}
