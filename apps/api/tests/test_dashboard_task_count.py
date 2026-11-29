from scenario_bundle_fixtures import bundle_library, imported, smoke_bundle, two_attempt_bundle
from test_ws23_organizations import create_org

__all__ = ['bundle_library']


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
    assert client.get(dashboard + '?group=all', headers=operator_headers).json()['scenario_task_count'] is None
    assert client.get(dashboard, headers=operator_headers).json()['scenario_task_count'] == 1
