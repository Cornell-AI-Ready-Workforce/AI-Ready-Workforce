"""Frozen instruments for tests that insert session rows directly."""
from types import SimpleNamespace

from app.repositories.session_instrument_write import frozen_instrument_values
from app.schemas.cases import CaseSpec


def session_instrument_columns(tenant_id):
    snapshot = {**dict.fromkeys((
        'snapshot_version', 'task_family', 'variant', 'task_prompt', 'pack', 'rubric',
        'flow_config', 'attempt', 'simulation_spec', 'session_scoring_policy',
    )), 'case': CaseSpec(tenant_id=tenant_id, title='Seed', scenario='Synthetic').model_dump(mode='json')}
    return frozen_instrument_values(SimpleNamespace(tenant_id=tenant_id, instrument_snapshot=snapshot), None)
