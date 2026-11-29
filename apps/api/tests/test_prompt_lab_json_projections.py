"""Raw-export reconstruction must use exported evidence and rebuild internal columns."""
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.models.sessions import SessionModel
from app.schemas.cases import CaseSpec
from app.services.export_serialization import serialized_row
from scripts.prompt_lab.adapters import assistant_restore, assistant_state
from scripts.prompt_lab.errors import LabError


def exported_session():
    case = CaseSpec(tenant_id='tenant_a', title='Frozen title', scenario='Synthetic')
    snapshot = {**dict.fromkeys((
        'snapshot_version', 'task_family', 'variant', 'task_prompt', 'pack', 'rubric',
        'flow_config', 'attempt', 'simulation_spec', 'session_scoring_policy',
    )), 'assistant_persona': 'generic_v3', 'case': case.model_dump(mode='json')}
    row = SessionModel(id=str(uuid4()), tenant_id='tenant_a', task_family_id=str(uuid4()),
                       candidate_id='candidate', status='active', is_preview=False,
                       policy={'raw_content_opt_in': True}, config_snapshot={}, instrument_snapshot=snapshot,
                       instrument_case_id=str(case.id), instrument_case_title=case.title,
                       instrument_assessment_format=case.assessment_format,
                       created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc))
    return serialized_row(row)


@pytest.mark.parametrize('damage,expected', [
    (None, 'assistant_turn_unavailable'),
    ('session', 'assistant_state_field_unavailable'),
    ('workspace_message', 'assistant_state_field_unavailable'),
])
def test_freeze_requires_exported_fields_and_accepts_omitted_projection_columns(monkeypatch, damage, expected):
    row = exported_session()
    assert not {'instrument_case_id', 'instrument_case_title', 'instrument_assessment_format'}.intersection(row)
    records = {name: [] for name in assistant_state.RECORDS}
    if damage == 'session':
        del row['policy']
    elif damage == 'workspace_message':
        records['workspace_messages'] = [{}]
    monkeypatch.setattr(assistant_state, 'load_records', lambda *args: (row, records))
    case = SimpleNamespace(input={'pid': 'participant', 'task': 1, 'turn': 1})
    with pytest.raises(LabError, match=f'^{expected}$'):
        assistant_state.freeze_state(case, SimpleNamespace())


def test_restore_rebuilds_case_columns_after_session_identity_remapping():
    row = exported_session()
    new_case = str(uuid4())
    row = assistant_state.remap(row, {row['instrument_snapshot']['case']['id']: new_case, 'tenant_a': 'scratch'})
    restored = assistant_restore.model_row(SessionModel, row)
    assert restored.instrument_case_id == new_case
    assert restored.instrument_case_title == row['instrument_snapshot']['case']['title']
    assert restored.instrument_assessment_format == row['instrument_snapshot']['case']['assessment_format']
    assert restored.tenant_id == restored.instrument_snapshot['case']['tenant_id'] == 'scratch'
