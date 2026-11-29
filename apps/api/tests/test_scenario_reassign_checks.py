"""A re-assignment that reuses the organization's copy runs the protocol and publication checks on that copy."""

from uuid import UUID

import pytest
from sqlalchemy import func, select
from retired_rows import RETIRED, detail, label, plant_family_protocol
from test_ws23_organizations import create_org
from test_ws23_scenarios import scenario_library

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import SessionLocal
from app.models.assessments import ScenarioAssignmentModel
from app.models.instruments import TaskFamilyModel
from app.repositories.family_content import load_family_content
from app.repositories.store import store
from app.services.org_portal import shared_portal_session

__all__ = ['scenario_library']


def _assigned_then_removed(client, operator_headers, scenario_library):
    org = create_org(client, operator_headers)
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios"
    first = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'one'}, json={'scenario_id': scenario_library})
    assert first.status_code == 201, first.text
    assert client.delete(f'{path}/{scenario_library}', headers=operator_headers).status_code == 200
    return org['organization_id'], path, first.json()['task_family_id']


def _reassign(client, operator_headers, scenario_library, path, tenant_id):
    response = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'two'}, json={'scenario_id': scenario_library})
    with SessionLocal() as db:
        count = db.scalar(select(func.count()).select_from(ScenarioAssignmentModel)
                          .where(ScenarioAssignmentModel.tenant_id == tenant_id))
    assert response.status_code == 409, response.text
    assert count == 1
    return response.json()


@pytest.mark.parametrize('protocol', RETIRED, ids=label)
def test_reassignment_refuses_a_copy_on_a_retired_protocol(client, operator_headers, scenario_library, protocol):
    tenant_id, path, local_id = _assigned_then_removed(client, operator_headers, scenario_library)
    plant_family_protocol(local_id, protocol=protocol)

    body = _reassign(client, operator_headers, scenario_library, path, tenant_id)

    assert (body['error_code'], body['detail']) == ('scoring_protocol_retired', detail(protocol, dump=True))


def test_reassignment_refuses_a_copy_that_fails_publication(client, operator_headers, scenario_library):
    tenant_id, path, local_id = _assigned_then_removed(client, operator_headers, scenario_library)
    with SessionLocal.begin() as db:
        db.get(TaskFamilyModel, local_id).governance_policy = {}

    body = _reassign(client, operator_headers, scenario_library, path, tenant_id)

    assert body['error_code'] == 'scenario_publication_invalid'


def test_reassignment_copy_read_sees_no_family_of_another_tenant(client, operator_headers, scenario_library):
    # The composite key fk_assignment_family keeps a removed row on its own tenant's family, so
    # this checks the read itself, in the scope assign_scenario opens for the organization.
    tenant_id, _path, local_id = _assigned_then_removed(client, operator_headers, scenario_library)
    with with_principal(PrincipalContext(tenant_id=tenant_id, user_id='operator', actor_type='operator')), \
            shared_portal_session(tenant_id, write=True) as db:
        assert load_family_content(store, db, UUID(local_id), tenant_id=tenant_id) is not None
        # The library family belongs to tenant_a, not to the assigned organization.
        assert load_family_content(store, db, UUID(scenario_library), tenant_id=tenant_id) is None
