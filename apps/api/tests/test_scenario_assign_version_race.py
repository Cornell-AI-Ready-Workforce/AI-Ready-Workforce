from test_ws23_scenarios import scenario_library

__all__ = ['scenario_library']


def test_assignment_refuses_content_that_changed_after_its_snapshot(client, operator_headers, scenario_library, monkeypatch):
    from sqlalchemy import func, select
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel
    from app.models.instruments import TaskFamilyModel
    from app.services import scenarios
    from test_ws23_organizations import create_org

    scenario_id = scenario_library
    org = create_org(client, operator_headers)['organization_id']
    load = scenarios.load_family_content

    def _snapshot_then_push(*args, **kwargs):
        content = load(*args, **kwargs)
        # A push commits between the library snapshot and the customer transaction's family lock.
        with SessionLocal.begin() as db:
            db.get(TaskFamilyModel, scenario_id).version = 2
        return content

    monkeypatch.setattr(scenarios, 'load_family_content', _snapshot_then_push)
    response = client.post(f'/v1/operator/organizations/{org}/scenarios', json={'scenario_id': scenario_id},
                           headers={**operator_headers, 'Idempotency-Key': 'assign-1'})
    assert response.status_code == 409, response.text
    assert response.json()['error_code'] == 'scenario_changed'
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ScenarioAssignmentModel)) == 0
        assert db.scalar(select(func.count()).select_from(AssessmentRunModel).where(
            AssessmentRunModel.organization_id == org)) == 0
    monkeypatch.setattr(scenarios, 'load_family_content', load)
    retry = client.post(f'/v1/operator/organizations/{org}/scenarios', json={'scenario_id': scenario_id},
                        headers={**operator_headers, 'Idempotency-Key': 'assign-1'})
    assert retry.status_code == 201, retry.text
