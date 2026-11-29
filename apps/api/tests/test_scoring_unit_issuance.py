"""A family that launch would refuse gets no participant link, new token or invite.

Run participants, the operator employee upload, study entry and open entry (assessment_participant_payload), link
regeneration and invites refuse a family without a scoring unit with 409 scoring_unit_required before any write.
A retired family refuses first, in launch order. A participant with a session re-enters it. Open entry checks the
family before it revokes a returning visitor's expired attempt or releases the entry token for a new link.
"""

from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.core.assessment_runs_common import _parse_datetime
from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.assessments import (AssessmentParticipantModel, AssessmentRunModel, EmployeeLinkModel,
                                    EmployeeUploadBatchModel)
from app.models.email import EmailDeliveryModel
from app.models.instruments import TaskFamilyModel
from app.repositories import session_clock
from app.repositories.runtime import case_repository, session_repository
from app.repositories.store import store
from app.services.assessment_runs_attempts import _ensure_next_assessment_attempt
from assessment_run_helpers import freeze_run_time
from retired_rows import MOVES, detail
from helpers import create_two_attempt_candidate_workspace_family
from test_assessment_invite_delivery import _configure_invites, _restore_invite_settings
from test_open_entry import VISITOR_ID
from test_study_entry import CONNECT_IDS, _create_run
from test_ws23_employee_links import employee_assignment, upload_employees
from test_ws23_scenarios import scenario_library
from session_fixture_writes import save_session_in_status

__all__ = ['employee_assignment', 'scenario_library']

NO_UNIT = ('scoring_unit_required', 'scoring_unit_required')


def _count(model) -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(model))


def _run_family(run_id) -> str:
    with SessionLocal() as db:
        return db.get(AssessmentRunModel, str(run_id)).task_family_id


def _drop_unit(task_family_id) -> None:
    # {} is no unit; the family keeps its binding.
    with SessionLocal.begin() as db:
        db.get(TaskFamilyModel, str(task_family_id)).scoring_config = {}


def _token_hash(participant_id) -> str:
    with SessionLocal() as db:
        return db.scalar(select(AssessmentParticipantModel.launch_token_hash)
                         .where(AssessmentParticipantModel.id == participant_id))


def _issued(client, admin_headers) -> tuple[str, dict]:
    run_id = _create_run(client, admin_headers, panel_study=False)
    response = client.post(f'/v1/assessment-runs/{run_id}/participants', headers=admin_headers,
                           json={'participant_label': 'Issued', 'participant_email': 'issued@example.test'})
    assert response.status_code == 201, response.text
    return run_id, response.json()


def _make_unlaunchable(family_id, *, retired: bool) -> tuple[str, str]:
    """Drop the unit, and retire the family first when asked; return the refusal that launch gives."""
    if retired:
        family = case_repository.get_task_family(family_id)
        family.flow_config.scoring_protocol, family.flow_config.scoring_binding = MOVES, None
        case_repository.save_task_family(family)
    _drop_unit(family_id)
    return ('scoring_protocol_retired', detail(MOVES)) if retired else NO_UNIT


def _refused(response, expected=NO_UNIT) -> None:
    assert response.status_code == 409, response.text
    assert (response.json()['error_code'], response.json()['detail']) == expected


@pytest.mark.parametrize('retired', [False, True], ids=['no unit', 'retired without a unit'])
def test_run_participants_refuse_a_family_that_launch_would_refuse(client, admin_headers, retired):
    run_id = _create_run(client, admin_headers, panel_study=False)
    expected = _make_unlaunchable(_run_family(run_id), retired=retired)

    response = client.post(f'/v1/assessment-runs/{run_id}/participants', headers=admin_headers,
                           json={'participant_label': 'No unit', 'participant_email': 'no-unit@example.test'})

    _refused(response, expected)
    assert _count(AssessmentParticipantModel) == 0


@pytest.mark.parametrize('entry', ['study', 'open'])
def test_study_and_open_entry_refuse_a_family_without_a_unit(client, admin_headers, monkeypatch, entry):
    run_id = _create_run(client, admin_headers, panel_study=entry == 'study',
                         policy={'improvement_bonus': False} if entry == 'open' else None)
    _drop_unit(_run_family(run_id))
    settings = get_settings()
    if entry == 'open':
        monkeypatch.setattr(settings, 'open_entry_org_slug', 'tenant-a')
        from app.models.organizations import OrganizationModel
        with SessionLocal.begin() as db:
            org = db.get(OrganizationModel, 'tenant_a')
            org.slug, org.open_entry_run_id = 'tenant-a', run_id
    else:
        monkeypatch.setattr(settings, 'study_entry_tenant_id', 'tenant_a')
        monkeypatch.setattr(settings, 'study_entry_run_id', run_id)

    if entry == 'study':
        response = client.post('/v1/assessment-study-entry', json=CONNECT_IDS)
    else:
        response = client.post('/v1/assessment-open-entry', json={'visitor_id': VISITOR_ID})

    _refused(response)
    assert _count(AssessmentParticipantModel) == 0


# A CSV whose rows are all skipped issues no link, but it still must not commit a batch.
@pytest.mark.parametrize('content', [b'email\na@acme.example\n', b'email\na@other.example\n'],
                         ids=['accepted row', 'every row skipped'])
def test_the_employee_upload_refuses_a_family_without_a_unit_and_writes_nothing(
        client, operator_headers, employee_assignment, content):
    org, assignment = employee_assignment
    _drop_unit(_run_family(assignment['run_id']))

    response = upload_employees(client, operator_headers, org, assignment['scenario_id'], content=content)

    _refused(response)
    for model in (EmployeeUploadBatchModel, EmployeeLinkModel, AssessmentParticipantModel):
        assert _count(model) == 0


@pytest.mark.parametrize('retired', [False, True], ids=['no unit', 'retired without a unit'])
@pytest.mark.parametrize('action', ['regenerate-link', 'send-invite', 'send-invites'])
def test_a_new_token_or_invite_refuses_a_family_that_launch_would_refuse(client, admin_headers, action, retired):
    # A refusal is not a delivery failure: no 503 and no failure audit row.
    run_id, participant = _issued(client, admin_headers)
    expected = _make_unlaunchable(_run_family(run_id), retired=retired)
    before = _token_hash(participant['id'])
    path = (f'/v1/assessment-runs/{run_id}/send-invites' if action == 'send-invites'
            else f"/v1/assessment-participants/{participant['id']}/{action}")

    previous = _configure_invites()
    try:
        response = client.post(path, headers=admin_headers)
    finally:
        _restore_invite_settings(previous)

    _refused(response, expected)
    assert _token_hash(participant['id']) == before
    assert _count(EmailDeliveryModel) == 0
    assert not [row for row in store.audit_logs if row.get('action') in {'send_invite_batch_failed', 'send_invite_failed'}]


def test_a_launched_participant_reenters_after_its_family_loses_the_unit(client, admin_headers):
    # Launch checks the family only for a new session; re-entry serves the frozen session.
    run_id, participant = _issued(client, admin_headers)
    token = participant['start_url'].split('token=', 1)[1]
    first = client.post('/v1/assessment-launch', json={'token': token})
    assert first.status_code == 201, first.text
    _drop_unit(_run_family(run_id))

    again = client.post('/v1/assessment-launch', json={'token': token})

    assert again.status_code == 200, again.text
    assert again.json()['session_id'] == first.json()['session_id']


def _open_visitor_launched(client, admin_headers, monkeypatch, *, timebox: bool = False) -> tuple[str, dict]:
    run_id = _create_run(client, admin_headers, panel_study=False, policy={'improvement_bonus': False})
    if timebox:
        # Launch copies the family's duration_minutes into the session policy.
        family = case_repository.get_task_family(_run_family(run_id))
        case_repository.save_task_family(family.model_copy(update={
            'governance_policy': {**(family.governance_policy or {}), 'duration_minutes': 45}}))
    monkeypatch.setattr(get_settings(), 'open_entry_org_slug', 'tenant-a')
    from app.models.organizations import OrganizationModel
    with SessionLocal.begin() as db:
        org = db.get(OrganizationModel, 'tenant_a')
        org.slug, org.open_entry_run_id = 'tenant-a', run_id
    first = client.post('/v1/assessment-open-entry', json={'visitor_id': VISITOR_ID})
    launched = client.post('/v1/assessment-launch', json={'token': first.json()['start_url'].split('token=', 1)[1]})
    assert launched.status_code == 201, launched.text
    return run_id, launched.json()


def test_a_returning_open_visitor_keeps_the_expired_attempt_when_the_family_has_no_unit(
        client, admin_headers, monkeypatch):
    # The expired attempt would be revoked for a new link, so the family check comes before the revoke.
    run_id, launched = _open_visitor_launched(client, admin_headers, monkeypatch)
    participant_id, session_id = UUID(launched['participant_id']), UUID(launched['session_id'])
    before = (_token_hash(str(participant_id)), session_repository.get_session(session_id).status)
    started = _parse_datetime(store.assessment_participants[participant_id]['launched_at'])
    _drop_unit(_run_family(run_id))
    freeze_run_time(monkeypatch, lambda: started + timedelta(hours=24))

    _refused(client.post('/v1/assessment-open-entry', json={'visitor_id': VISITOR_ID}))

    assert store.assessment_participants[participant_id]['revoked_at'] is None
    assert (_token_hash(str(participant_id)), session_repository.get_session(session_id).status) == before
    assert _count(AssessmentParticipantModel) == 1


def test_a_returning_open_visitor_whose_timebox_ran_out_resumes_after_the_family_loses_the_unit(
        client, admin_headers, monkeypatch):
    # The due freeze submits the session before the family check, so the visitor re-enters as launch allows.
    run_id, launched = _open_visitor_launched(client, admin_headers, monkeypatch, timebox=True)
    participant_id, session_id = UUID(launched['participant_id']), UUID(launched['session_id'])
    started = client.post(f'/v1/sessions/{session_id}/events',
                          headers={'Authorization': f"Bearer {launched['access_token']}"},
                          json={'events': [{'event_type': 'candidate_preflight_acknowledged', 'payload': {}},
                                           {'event_type': 'preflight_completed',
                                            'payload': {'source': 'cowork_preflight'}}]})
    assert started.status_code == 202, started.text
    future = _parse_datetime(store.assessment_participants[participant_id]['launched_at']) + timedelta(hours=24)
    _drop_unit(_run_family(run_id))
    freeze_run_time(monkeypatch, lambda: future)
    monkeypatch.setattr(session_clock, '_now', lambda: future)

    again = client.post('/v1/assessment-open-entry', json={'visitor_id': VISITOR_ID})

    assert again.status_code == 200, again.text
    assert session_repository.get_session(session_id).status == 'submitted'
    assert store.assessment_participants[participant_id]['revoked_at'] is None


def test_a_returning_open_visitor_keeps_the_task1_token_when_task2_is_revoked_and_the_family_has_no_unit(
        client, admin_headers, monkeypatch):
    # A revoked Task 2 also leads to a new link, which would release Task 1's entry token first.
    family = create_two_attempt_candidate_workspace_family()
    run = client.post('/v1/assessment-runs', headers=admin_headers, json={
        'title': 'Open two-attempt run', 'task_family_id': str(family.id),
        'policy': {'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback'}})
    assert run.status_code == 201, run.text
    monkeypatch.setattr(get_settings(), 'open_entry_org_slug', 'tenant-a')
    from app.models.organizations import OrganizationModel
    with SessionLocal.begin() as db:
        org = db.get(OrganizationModel, 'tenant_a')
        org.slug, org.open_entry_run_id = 'tenant-a', run.json()['id']
    first = client.post('/v1/assessment-open-entry', json={'visitor_id': VISITOR_ID})
    launched = client.post('/v1/assessment-launch', json={'token': first.json()['start_url'].split('token=', 1)[1]})
    assert launched.status_code == 201, launched.text
    participant_id, session_id = UUID(launched.json()['participant_id']), UUID(launched.json()['session_id'])
    save_session_in_status(session_repository.get_session(session_id).model_copy(update={'status': 'scored'}))
    assert _ensure_next_assessment_attempt(store.assessment_participants[participant_id], session_id=session_id,
                                           tenant_id='tenant_a')[0]
    task2 = next(row for row in store.assessment_participants.values()
                 if row.get('source_session_id') == str(session_id))
    revoked = client.post(f"/v1/assessment-runs/{run.json()['id']}/participants/{task2['id']}/revoke",
                          headers=admin_headers, json={'reason': 'operator revoke'})
    assert revoked.status_code == 200, revoked.text
    before = _token_hash(str(participant_id))
    _drop_unit(family.id)

    _refused(client.post('/v1/assessment-open-entry', json={'visitor_id': VISITOR_ID}))

    assert _token_hash(str(participant_id)) == before
    assert _count(AssessmentParticipantModel) == 2
