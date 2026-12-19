from scenario_bundle_fixtures import bundle_library, imported, smoke_bundle, two_attempt_bundle
from test_ws23_organizations import create_org
from test_build_library_unit import LABEL, source_bundle
from test_scoring_unit_dimensions import one_task_bundle

__all__ = ['bundle_library', 'source_bundle']


def test_dashboard_reports_filtered_scenario_task_count_without_employee_rows(client, operator_headers, bundle_library):
    org = create_org(client, operator_headers)
    path = f"/v1/operator/organizations/{org['organization_id']}"
    dashboard = path + '/portal-view/dashboard'
    assert client.get(dashboard, headers=operator_headers).json()['scenario_task_count'] is None
    scenarios = [imported(client, operator_headers, bundle, slug=f'tasks-{count}', key=f'import-{count}')
                 for count, bundle in ((1, smoke_bundle()), (2, two_attempt_bundle()))]
    for count, scenario_id in enumerate(scenarios, 1):
        assigned = client.post(path + '/scenarios', headers={**operator_headers, 'Idempotency-Key': str(count)},
                              json={'scenario_id': scenario_id})
        assert assigned.status_code == 201, assigned.text
        response = client.get(dashboard + f'?group=scn:{scenario_id}', headers=operator_headers)
        assert response.status_code == 200, response.text
        assert response.json()['scenario_task_count'] == count
        skills = response.json()['dimensions']
        assert [item['key'] for item in skills] == [
            'delegation', 'description', 'discernment', 'diligence', 'adaptive_flexibility',
        ]
        assert all(item['task_1']['mean'] is None for item in skills)
    assert client.get(dashboard + '?group=all', headers=operator_headers).json()['scenario_task_count'] is None
    assert client.get(dashboard, headers=operator_headers).json()['scenario_task_count'] == 1


def test_empty_dashboard_keeps_only_the_assigned_skill(
    client, operator_headers, bundle_library, source_bundle, tmp_path,
):
    from scripts import build_library_unit
    from aiw_ops_lib.scenario_bundles import read_folder

    source = one_task_bundle(source_bundle, tmp_path / 'one', ['description'])
    output = tmp_path / 'output'
    assert build_library_unit.main([str(source), str(output), LABEL]) == 0
    scenario = imported(client, operator_headers, read_folder(output), slug='one-skill')
    org = create_org(client, operator_headers)
    path = f"/v1/operator/organizations/{org['organization_id']}"
    assignment = client.post(path + '/scenarios', headers={**operator_headers, 'Idempotency-Key': 'one'},
                             json={'scenario_id': scenario})
    assert assignment.status_code == 201, assignment.text
    dashboard = client.get(path + '/portal-view/dashboard', headers=operator_headers)
    assert dashboard.status_code == 200, dashboard.text
    assert [item['key'] for item in dashboard.json()['dimensions']] == ['description', 'adaptive_flexibility']
    assert dashboard.json()['people_scored'] == {'task_1': 0, 'task_2': 0, 'both': 0}
