"""A rubric-changing push keeps Task 2 on the copy used for Task 1 (L618, D14)."""

from copy import deepcopy
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel, AssessmentRunModel
from app.models.instruments import TaskFamilyModel
from app.models.sessions import SessionModel
from app.services.assessment_attempt_family import launch_family_id
from scenario_bundle_fixtures import SMOKE, bundle_library, imported, push
from scripts import aiw_ops  # noqa: F401 (adds aiw_ops_lib to the import path)
from scripts.build_recovery_day_unit import recovery_day_unit
from aiw_ops_lib.scenario_bundles import read_folder
from steps_unit import reference
from test_scenario_assignment_modes import assign
from test_scenario_version_reassignment import stored
from test_scoring_unit_checks import compiled
from test_ws23_organizations import create_org

__all__ = ['bundle_library']


def _rubric_sha(family_id):
    return compiled(stored(TaskFamilyModel, family_id)['scoring_config']).rubric.sha256


@pytest.mark.parametrize('mode', ['follow_latest', 'pinned'])
def test_rubric_push_keeps_task2_on_task1_copy(client, operator_headers, bundle_library, mode):
    changed = read_folder(SMOKE.parent / 'ai-fluency-recovery-day-v3')
    assert changed['scoring'] == recovery_day_unit('recovery_day_v3')
    bundle = deepcopy(changed)
    bundle['scoring'] = recovery_day_unit('recovery_day_v1')
    bundle['manifest']['flow_config']['scoring_binding'] = reference(bundle['scoring'])
    scenario = imported(client, operator_headers, bundle)
    org = create_org(client, operator_headers)
    assigned = assign(client, operator_headers, org, scenario, mode=mode)
    assert assigned.status_code == 201, assigned.text
    assignment = assigned.json()
    tenant, copy_id = org['organization_id'], assignment['task_family_id']
    session_id, group_id, task2_id = str(uuid4()), str(uuid4()), str(uuid4())
    now = datetime.now(timezone.utc)
    principal = PrincipalContext(tenant_id=tenant, user_id='test', actor_type='operator')
    with with_principal(principal), SessionLocal.begin() as db:
        db.add(SessionModel(id=session_id, tenant_id=tenant, task_family_id=copy_id, candidate_id=group_id,
            status='scored', is_preview=False, policy={'attempt_index': 1, 'attempt_group_id': group_id},
            config_snapshot={}, instrument_snapshot={}, instrument_case_id=str(uuid4()),
            instrument_case_title='Synthetic', instrument_assessment_format='analysis', created_at=now, updated_at=now))
        db.flush()
        for attempt in (1, 2):
            db.add(AssessmentParticipantModel(id=str(uuid4()) if attempt == 1 else task2_id,
                organization_id=tenant, run_id=assignment['run_id'], task_family_id=copy_id,
                session_id=session_id if attempt == 1 else None, participant_label='Synthetic',
                participant_email='synthetic@example.test', launch_token_hash=uuid4().hex + uuid4().hex,
                is_preview=False, attempt_group_id=group_id, attempt_index=attempt,
                source_session_id=session_id if attempt == 2 else None, scored_at=now if attempt == 1 else None))
        db.flush()
        # This documents the fixture's starting state: Task 2 has no session.
        assert not db.scalar(select(SessionModel.id).where(
            SessionModel.tenant_id == tenant, SessionModel.policy['attempt_index'].as_integer() == 2))

    old_sha = _rubric_sha(copy_id)
    assert _rubric_sha(scenario) == old_sha
    response = push(client, operator_headers, scenario, changed)
    assert response.status_code == 200, response.text
    assert _rubric_sha(scenario) != old_sha
    assert _rubric_sha(copy_id) == old_sha

    run = stored(AssessmentRunModel, assignment['run_id'])
    assert (run['task_family_id'] != copy_id) == (mode == 'follow_latest')
    # Follow-latest tests source-family routing; pinned tests copy preservation.
    participant = stored(AssessmentParticipantModel, task2_id)
    with with_principal(principal):
        assert launch_family_id(run, participant, tenant) == UUID(copy_id)
        fresh = launch_family_id(run, {'attempt_index': 1}, tenant)
        assert _rubric_sha(fresh) == (_rubric_sha(scenario) if mode == 'follow_latest' else old_sha)
