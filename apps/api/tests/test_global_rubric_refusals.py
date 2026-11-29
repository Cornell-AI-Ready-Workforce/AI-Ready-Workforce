"""Activation and scenario push refuse a family whose rubric has no owner, and leave that rubric unchanged.

The main suite connects as a superuser, so RLS does not stop these writes here: the application refusal does.
"""
from app.repositories.store import store
from scenario_bundle_fixtures import bundle_library, family_row, imported, operator_outcomes, push
from test_scenario_bundle_push import _changed
from test_sync_family_script import authored_activation

__all__ = ['authored_activation', 'bundle_library']


def _make_global(rubric_id) -> dict:
    row = {**store.rubrics[rubric_id], 'owner_tenant_id': None}
    store.rubrics[rubric_id] = row
    return store.rubrics[rubric_id]


def test_activation_refuses_a_family_on_a_global_rubric(client, admin_headers, authored_activation):
    family, payload, _ = authored_activation
    before = _make_global(family.rubric_id)
    family_before = store.task_families[family.id]

    response = client.post(f'/v1/task-families/{family.id}/activate', headers=admin_headers, json=payload)

    assert (response.status_code, response.json()['detail']) == (400, 'activation_rubric_global')
    assert store.rubrics[family.rubric_id] == before
    assert store.task_families[family.id] == family_before


def test_push_refuses_a_scenario_on_a_global_rubric(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers)
    rubric_id = family_row(scenario_id).rubric_id
    before = _make_global(rubric_id)

    response = push(client, operator_headers, scenario_id, _changed())

    assert (response.status_code, response.json()['error_code']) == (409, 'scenario_rubric_global')
    assert store.rubrics[rubric_id] == before
    assert family_row(scenario_id).version == 1
    assert operator_outcomes('scenario_bundle_push') == ['denied']
