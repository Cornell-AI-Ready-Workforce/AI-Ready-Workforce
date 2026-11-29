"""What an import dry run writes, with a password session and with an operator API key."""
from collections import Counter

import pytest

from scenario_bundle_fixtures import bundle_library, import_bundle, smoke_bundle
from test_operator_api_keys import create_key, key_headers, key_row

__all__ = ['bundle_library']

KEY = 'import-1'


def _state() -> dict:
    from sqlalchemy import func, select
    from app.db.session import SessionLocal
    from app.models.assessments import ScenarioRegistrationModel, ScenarioRevisionModel
    from app.models.events import AuditLogModel, PlatformOperatorAuditLogModel
    from app.models.instruments import CaseSpecModel, SourcePackModel, TaskFamilyModel
    from app.models.memory import MemoryEntryModel

    content = (TaskFamilyModel, ScenarioRevisionModel, ScenarioRegistrationModel, CaseSpecModel, SourcePackModel,
               MemoryEntryModel, AuditLogModel)
    with SessionLocal() as db:
        return {
            'content': {model.__tablename__: db.scalar(select(func.count()).select_from(model)) for model in content},
            'idempotency': db.scalar(select(func.count()).select_from(ScenarioRevisionModel).where(
                ScenarioRevisionModel.import_idempotency_key == KEY)),
            'operator_audit': Counter(db.execute(select(PlatformOperatorAuditLogModel.action,
                                                        PlatformOperatorAuditLogModel.outcome)).all()),
        }


def _unknown_key_bundle() -> dict:
    bundle = smoke_bundle()
    bundle['manifest']['flow_config']['scoring_mode'] = 'moves_v2'
    return bundle


@pytest.mark.parametrize('case', ['success', 'replay', 'refused'])
@pytest.mark.parametrize('credential', ['password', 'api_key'])
def test_a_dry_run_writes_only_the_refusal_audit_and_the_key_use(client, operator_headers, bundle_library,
                                                                   credential, case):
    created = create_key(client, operator_headers) if credential == 'api_key' else None
    headers = key_headers(created) if created else operator_headers
    if case == 'replay':
        assert import_bundle(client, operator_headers).status_code == 201
    before = _state()
    if created:
        assert key_row(created['id']).last_used_at is None

    response = import_bundle(client, headers, _unknown_key_bundle() if case == 'refused' else None, dry_run=True)

    after = _state()
    if case == 'refused':
        assert (response.status_code, response.json()['error_code']) == (422, 'bundle_invalid')
    else:
        assert response.status_code == 200, response.text
        assert response.json()['dry_run'] is True
        assert (response.json()['scenario_id'] is None) == (case == 'success')
    # No scenario, revision, registration, tenant audit or idempotency record.
    assert after['content'] == before['content']
    assert after['idempotency'] == before['idempotency'] == (1 if case == 'replay' else 0)
    added = after['operator_audit'] - before['operator_audit']
    assert before['operator_audit'] - after['operator_audit'] == Counter()
    expected = Counter({('scenario_bundle_import', 'denied'): 1} if case == 'refused' else {})
    if created:
        expected[('operator_api_key_use', 'success')] += 1
        assert key_row(created['id']).last_used_at is not None
    assert added == expected
