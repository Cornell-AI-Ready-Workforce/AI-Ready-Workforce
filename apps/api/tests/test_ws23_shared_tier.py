import csv
from io import StringIO

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.organizations import TenantConfigModel
from test_ws23_employee_links import employee_assignment as employee_assignment, upload_employees
from test_ws23_organizations import create_org
from test_ws23_scenarios import scenario_library as scenario_library
from test_ws23_staff_auth import PASSWORD, add_staff, complete


def restrict_tier(org, tier):
    with SessionLocal.begin() as db:
        db.get(TenantConfigModel, org['organization_id']).isolation_tier = tier


def database_rows():
    # Include updates and audit side effects, not just newly inserted rows.
    with SessionLocal() as db:
        return {
            table.name: db.execute(select(table).order_by(*table.primary_key.columns)).all()
            for table in TenantConfigModel.metadata.sorted_tables
        }


def assert_rejected_without_writes(response, before):
    assert response.status_code == 409, response.text
    assert response.json()['error_code'] == 'isolated_tenant_unsupported'
    assert response.json()['detail'] == 'This operation requires a shared-tier organization. Contact the platform operator.'
    assert database_rows() == before


@pytest.mark.parametrize('tier', ['isolated_data', 'dedicated'])
@pytest.mark.parametrize('flow', ['setup-inspect', 'setup-complete', 'sign-in', 'add', 'setup-link', 'disable'])
def test_password_staff_flows_reject_nonshared_tier_without_writes(client, operator_headers, tier, flow):
    org = create_org(client, operator_headers)
    link = add_staff(client, operator_headers, org, role='org_staff')
    if flow == 'sign-in':
        assert complete(client, link).status_code == 200
    restrict_tier(org, tier)
    before = database_rows()
    host = {'x-aiw-org-slug': org['slug']}
    staff_path = f"/v1/operator/organizations/{org['organization_id']}/staff"
    if flow == 'setup-inspect':
        response = client.post('/v1/staff-auth/setup/inspect', headers=host,
                               json={'token': link['setup_url'].rsplit('/', 1)[1]})
    elif flow == 'setup-complete':
        response = complete(client, link)
    elif flow == 'sign-in':
        response = client.post('/v1/staff-auth/sign-in', headers=host,
                               json={'email': 'admin@acme.example', 'password': PASSWORD})
    elif flow == 'add':
        response = client.post(staff_path, headers=operator_headers,
                               json={'email': 'new@acme.example', 'role': 'org_staff'})
    else:
        response = client.post(f"{staff_path}/{link['membership_id']}/{flow}", headers=operator_headers)
    assert_rejected_without_writes(response, before)


@pytest.mark.parametrize('tier', ['isolated_data', 'dedicated'])
@pytest.mark.parametrize('flow', ['upload', 'inspect', 'launch'])
def test_employee_flows_reject_nonshared_tier_without_writes(client, operator_headers, employee_assignment, tier, flow):
    org, assignment = employee_assignment
    uploaded = upload_employees(client, operator_headers, org, assignment['scenario_id'])
    assert uploaded.status_code == 201, uploaded.text
    download = client.get(
        f"/v1/operator/organizations/{org['organization_id']}/employee-uploads/{uploaded.json()['id']}/links.csv",
        headers=operator_headers,
    )
    assert download.status_code == 200, download.text
    token = next(csv.DictReader(StringIO(download.text)))['link'].rsplit('/', 1)[1]
    restrict_tier(org, tier)
    before = database_rows()
    if flow == 'upload':
        response = upload_employees(client, operator_headers, org, assignment['scenario_id'],
                                    content=b'email\nnew@acme.example\n', key='new-upload')
    else:
        path = '/v1/employee-links/inspect' if flow == 'inspect' else '/v1/assessment-launch'
        response = client.post(path, headers={'x-aiw-org-slug': org['slug']}, json={'token': token})
    assert_rejected_without_writes(response, before)


@pytest.mark.parametrize('tier', ['isolated_data', 'dedicated'])
def test_assignment_rejects_nonshared_tier_without_writes(client, operator_headers, scenario_library, tier):
    org = create_org(client, operator_headers)
    restrict_tier(org, tier)
    before = database_rows()
    response = client.post(f"/v1/operator/organizations/{org['organization_id']}/scenarios",
                           headers={**operator_headers, 'Idempotency-Key': 'assign'},
                           json={'scenario_id': scenario_library})
    assert_rejected_without_writes(response, before)
