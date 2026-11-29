from copy import deepcopy
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest

from app.core.config import get_settings
from app.repositories.runtime import case_repository, session_repository
from app.services.assessment_runs_tokens import _completion_code, panel_completion_for_session
from authored_manifest_files import activation_unit, first_attempt_only
from steps_served import serve_steps
from test_feedback_reaction import _submit
from test_sync_family_script import authored_activation

from test_study_entry import CONNECT_IDS, SESSION_ID, STUDY_RUN_ID, _configure_completion_pair, _create_run, _create_two_attempt_family

__all__ = ['authored_activation']


def test_panel_completion_prefers_configured_redirect_on_study_run_final_attempt(
    monkeypatch,
) -> None:
    _configure_completion_pair(monkeypatch)
    code, redirect_url = panel_completion_for_session(
        task_count=2,
        session_id=SESSION_ID,
        policy={"panel_study": True},
        run_id=STUDY_RUN_ID,
        attempt_role="final_memo",
        external_ref=CONNECT_IDS,
    )
    assert code is None
    assert redirect_url == (
        "https://connect.cloudresearch.com/participant/project/F000000001/complete"
        "?participantId=cnct7f3b9921179a&assignmentId=asgn58c174ca4b38"
        "&projectId=019ff6ac-58c1-74ca-ab38-8bba067d7e4f"
        "&platformSessionId=11111111-1111-1111-1111-111111111111"
    )


def test_panel_completion_merges_existing_redirect_query(monkeypatch) -> None:
    _configure_completion_pair(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(
        settings,
        "study_completion_redirect_url",
        "https://survey.example.test/post?source=qualtrics&empty=#post",
    )
    code, redirect_url = panel_completion_for_session(
        task_count=2,
        session_id=SESSION_ID,
        policy={"panel_study": True},
        run_id=STUDY_RUN_ID,
        attempt_role="final_memo",
        external_ref={
            "participant_id": "p /?",
            "assignment_id": "a&=1",
            "project_id": "project ü",
        },
    )
    assert code is None
    assert redirect_url == (
        "https://survey.example.test/post?source=qualtrics&empty="
        "&participantId=p+%2F%3F&assignmentId=a%26%3D1"
        "&projectId=project+%C3%BC"
        "&platformSessionId=11111111-1111-1111-1111-111111111111#post"
    )


def test_panel_completion_without_redirect_returns_configured_code(monkeypatch) -> None:
    _configure_completion_pair(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(settings, "study_completion_redirect_url", "")
    code, redirect_url = panel_completion_for_session(
        task_count=2,
        session_id=SESSION_ID,
        policy={"panel_study": True},
        run_id=STUDY_RUN_ID,
        attempt_role="final_memo",
    )
    assert code == "F000000001"
    assert redirect_url is None


def test_panel_completion_final_attempt_mints_code_when_nothing_configured(
    monkeypatch,
) -> None:
    _configure_completion_pair(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(settings, "study_completion_redirect_url", "")
    monkeypatch.setattr(settings, "study_completion_code", None)
    code, redirect_url = panel_completion_for_session(
        task_count=2,
        session_id=SESSION_ID,
        policy={"panel_study": True},
        run_id=STUDY_RUN_ID,
        attempt_role="final_memo",
    )
    assert code == _completion_code(SESSION_ID)
    assert redirect_url is None


def test_panel_completion_redirect_omits_missing_connect_ids(monkeypatch) -> None:
    _configure_completion_pair(monkeypatch)
    code, redirect_url = panel_completion_for_session(
        task_count=2,
        session_id=SESSION_ID,
        policy={"panel_study": True},
        run_id=STUDY_RUN_ID,
        attempt_role="final_memo",
        external_ref={"participant_id": "participant-only"},
    )
    assert code is None
    assert redirect_url == (
        "https://connect.cloudresearch.com/participant/project/F000000001/complete"
        "?participantId=participant-only"
        "&platformSessionId=11111111-1111-1111-1111-111111111111"
    )


def test_panel_completion_never_surfaces_on_baseline_attempt(monkeypatch) -> None:
    """Attempt 1 must offer no exit: no code, no return link (D87/D90)."""
    _configure_completion_pair(monkeypatch)
    code, redirect_url = panel_completion_for_session(
        task_count=2,
        session_id=SESSION_ID,
        policy={"panel_study": True},
        run_id=STUDY_RUN_ID,
        attempt_role="baseline_evidence",
    )
    assert code is None
    assert redirect_url is None


def test_panel_completion_matches_noncanonical_configured_run_id(
    monkeypatch,
) -> None:
    _configure_completion_pair(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(settings, "study_entry_run_id", STUDY_RUN_ID.upper())
    code, redirect_url = panel_completion_for_session(
        task_count=2,
        session_id=SESSION_ID,
        policy={"panel_study": True},
        run_id=STUDY_RUN_ID,
        attempt_role="final_memo",
        external_ref=CONNECT_IDS,
    )
    assert code is None
    assert redirect_url is not None


def test_panel_completion_configured_pair_stays_off_other_panel_runs(
    monkeypatch,
) -> None:
    """An unrelated employer panel run keeps its minted code and gets no
    Connect redirect."""
    _configure_completion_pair(monkeypatch)
    code, redirect_url = panel_completion_for_session(
        task_count=2,
        session_id=SESSION_ID,
        policy={"panel_study": True},
        run_id="33333333-3333-3333-3333-333333333333",
        attempt_role="final_memo",
    )
    assert code == _completion_code(SESSION_ID)
    assert redirect_url is None




def test_panel_completion_absent_for_non_panel_sessions() -> None:
    code, redirect_url = panel_completion_for_session(
        task_count=1,
        session_id=SESSION_ID,
        policy={},
        run_id=STUDY_RUN_ID,
        attempt_role="single",
    )
    assert code is None
    assert redirect_url is None



@pytest.mark.parametrize('source', ['platform', 'organization'])
@pytest.mark.parametrize('redirect', [True, False])
def test_panel_completion_one_task_study_run_gets_configured_exit(
    client, admin_headers, operator_headers, monkeypatch, source, redirect,
):
    from test_org_entry import configure

    run_id = _create_run(client, admin_headers)
    _configure_completion_pair(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(settings, 'study_entry_run_id', run_id)
    if not redirect:
        monkeypatch.setattr(settings, 'study_completion_redirect_url', '')
    if source == 'organization':
        configure(client, operator_headers, study_entry_run_id=run_id,
                  study_completion_redirect_url=settings.study_completion_redirect_url or None,
                  study_completion_code=settings.study_completion_code)
        monkeypatch.setattr(settings, 'study_entry_run_id', None)
    code, url = panel_completion_for_session(
        task_count=1,
        session_id=SESSION_ID, tenant_id='tenant_a', policy={'panel_study': True}, run_id=run_id,
        attempt_role='single', external_ref=CONNECT_IDS)
    if redirect:
        assert code is None
        assert url == (
            'https://connect.cloudresearch.com/participant/project/F000000001/complete'
            '?participantId=cnct7f3b9921179a&assignmentId=asgn58c174ca4b38'
            '&projectId=019ff6ac-58c1-74ca-ab38-8bba067d7e4f'
            '&platformSessionId=11111111-1111-1111-1111-111111111111')
    else:
        assert (code, url) == ('F000000001', None)


def test_panel_completion_task_one_only_sitting_on_two_task_run_gets_minted_code(
    client, admin_headers, monkeypatch,
):
    family = _create_two_attempt_family()
    created = client.post('/v1/assessment-runs', headers=admin_headers, json={
        'title': 'Subset', 'task_family_id': str(family.id), 'panel_study': True,
        'attempt_keys': [family.flow_config.attempts[0].key],
        'policy': {'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback'}})
    assert created.status_code == 201, created.text
    run_id = created.json()['id']
    _configure_completion_pair(monkeypatch)
    monkeypatch.setattr(get_settings(), 'study_entry_run_id', run_id)
    code, url = panel_completion_for_session(
        task_count=2,
        session_id=SESSION_ID, policy={'panel_study': True}, run_id=run_id,
        attempt_role='single', external_ref=CONNECT_IDS)
    assert (code, url) == (_completion_code(SESSION_ID), None)


@pytest.mark.parametrize('initial_tasks', [1, 2])
@pytest.mark.parametrize('source', ['platform', 'organization'])
def test_single_study_exit_keeps_the_task_count_frozen_before_activation(
    client, admin_headers, operator_headers, monkeypatch, authored_activation, initial_tasks, source,
):
    from test_org_entry import configure

    family, payload, _ = authored_activation
    full_payload = deepcopy(payload)
    activate = f'/v1/task-families/{family.id}/activate'
    if initial_tasks == 1:
        first_attempt_only(family.id, payload)
        activated = client.post(activate, headers=admin_headers, json=payload)
        assert activated.status_code == 200, activated.text
    created = client.post('/v1/assessment-runs', headers=admin_headers, json={
        'title': 'Study', 'task_family_id': str(family.id), 'status': 'active', 'panel_study': True,
        'attempt_keys': [family.flow_config.attempts[0].key],
        'policy': {'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback'}})
    assert created.status_code == 201, created.text
    run_id = created.json()['id']
    _configure_completion_pair(monkeypatch)
    settings = get_settings()
    monkeypatch.setattr(settings, 'study_entry_tenant_id', 'tenant_a')
    monkeypatch.setattr(settings, 'study_entry_run_id', run_id)
    if source == 'organization':
        configure(client, operator_headers, study_entry_run_id=run_id,
                  study_completion_redirect_url=settings.study_completion_redirect_url,
                  study_completion_code=settings.study_completion_code)
        monkeypatch.setattr(settings, 'study_entry_run_id', None)
    entered = client.post('/v1/assessment-study-entry', json={
        **CONNECT_IDS, **({'org_slug': 'tenant-a'} if source == 'organization' else {})})
    assert entered.status_code == 201, entered.text
    launched = client.post('/v1/assessment-launch', json={'token': entered.json()['start_url'].split('token=', 1)[1]})
    assert launched.status_code == 201, launched.text
    session_id = launched.json()['session_id']
    headers = {'Authorization': f"Bearer {launched.json()['access_token']}"}
    session = session_repository.get_session(UUID(session_id))
    assert session.policy['attempt_role'] == 'single'
    frozen = deepcopy(session.instrument_snapshot)
    assert len(frozen['flow_config']['attempts']) == initial_tasks
    if initial_tasks == 2:
        first_attempt_only(family.id, payload)
    else:
        payload = full_payload
        activation_unit(family.id, payload)
    activated = client.post(activate, headers=admin_headers, json=payload)
    assert activated.status_code == 200, activated.text
    assert len(case_repository.get_task_family(family.id).flow_config.attempts) == 3 - initial_tasks
    _submit(client, {'session_id': session_id, 'headers': headers})
    serve_steps(session_id)
    recorded = client.post(f'/v1/assessment-sessions/{session_id}/feedback-reaction',
                           headers=headers, json={'usefulness': 'very'})
    assert recorded.status_code == 201, recorded.text
    response = client.get(f'/v1/assessment-sessions/{session_id}/debrief', headers=headers)
    assert response.status_code == 200, response.text
    assert session_repository.get_session(UUID(session_id)).instrument_snapshot == frozen
    body = response.json()
    if initial_tasks == 2:
        assert (body['completion_code'], body['completion_redirect_url']) == (_completion_code(session_id), None)
    else:
        assert body['completion_code'] is None
        parts = urlsplit(body['completion_redirect_url'])
        assert parts.netloc == 'connect.cloudresearch.com'
        assert parse_qs(parts.query) == {
            'participantId': [CONNECT_IDS['participant_id']], 'assignmentId': [CONNECT_IDS['assignment_id']],
            'projectId': [CONNECT_IDS['project_id']], 'platformSessionId': [session_id]}
