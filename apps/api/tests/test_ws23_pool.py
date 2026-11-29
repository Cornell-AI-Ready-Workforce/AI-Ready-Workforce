import csv
from contextlib import contextmanager
from io import StringIO

import pytest
from sqlalchemy import event
from sqlalchemy.pool import Pool

from test_ws23_employee_links import employee_assignment as employee_assignment, upload_employees
from test_ws23_scenarios import scenario_library as scenario_library
from test_ws23_staff_auth import PASSWORD, add_staff, bearer, complete


@contextmanager
def connection_peak():
    counts = {'active': 0, 'peak': 0}

    def checkout(*_):
        counts['active'] += 1
        counts['peak'] = max(counts['peak'], counts['active'])

    def checkin(*_):
        counts['active'] -= 1

    event.listen(Pool, 'checkout', checkout)
    event.listen(Pool, 'checkin', checkin)
    try:
        yield counts
    finally:
        event.remove(Pool, 'checkout', checkout)
        event.remove(Pool, 'checkin', checkin)
    assert counts['active'] == 0


@pytest.mark.parametrize('flow', [
    'setup-complete', 'sign-in', 'upload', 'launch', 'download', 'dashboard', 'portal-enter',
])
def test_portal_request_checks_out_at_most_one_connection(client, operator_headers, employee_assignment, flow):
    org, assignment = employee_assignment
    admin = bearer(complete(client, add_staff(client, operator_headers, org)))
    pending = add_staff(client, operator_headers, org, email='pending@acme.example', role='org_staff')
    uploaded = upload_employees(client, operator_headers, org, assignment['scenario_id'])
    assert uploaded.status_code == 201, uploaded.text
    prefix = f"/v1/operator/organizations/{org['organization_id']}"
    download = f"{prefix}/employee-uploads/{uploaded.json()['id']}/links.csv"
    csv_response = client.get(download, headers=operator_headers)
    assert csv_response.status_code == 200, csv_response.text
    token = next(csv.DictReader(StringIO(csv_response.text)))['link'].rsplit('/', 1)[1]
    host = {'x-aiw-org-slug': org['slug']}
    requests = {
        'setup-complete': lambda: complete(client, pending),
        'sign-in': lambda: client.post('/v1/staff-auth/sign-in', headers=host,
            json={'email': 'admin@acme.example', 'password': PASSWORD}),
        'upload': lambda: upload_employees(client, operator_headers, org, assignment['scenario_id'],
            content=b'email\nnew@acme.example\n', key='new-upload'),
        'launch': lambda: client.post('/v1/assessment-launch', headers=host, json={'token': token}),
        'download': lambda: client.get(download, headers=operator_headers),
        'dashboard': lambda: client.get('/v1/org-portal/dashboard', headers=admin),
        'portal-enter': lambda: client.post(prefix+'/portal-view', headers=operator_headers),
    }
    with connection_peak() as counts:
        response = requests[flow]()
    assert response.status_code in (200, 201), response.text
    assert counts['peak'] == 1, (flow, counts)


def test_launch_rejects_tier_change_after_validation_without_leaks(client, operator_headers, employee_assignment, monkeypatch):
    from app.db.session import SessionLocal
    from app.models.sessions import SessionModel
    from app.models.organizations import TenantConfigModel
    from app.services import employee_links

    org, assignment = employee_assignment
    uploaded = upload_employees(client, operator_headers, org, assignment['scenario_id'])
    download = client.get(
        f"/v1/operator/organizations/{org['organization_id']}/employee-uploads/{uploaded.json()['id']}/links.csv",
        headers=operator_headers,
    )
    token = next(csv.DictReader(StringIO(download.text)))['link'].rsplit('/', 1)[1]
    original = employee_links.validate_employee_invitation

    # The tier flips after validation closes, so only the session hook can catch it.
    def validate_then_isolate(payload, org_slug):
        result = original(payload, org_slug)
        with SessionLocal.begin() as db:
            db.get(TenantConfigModel, org['organization_id']).isolation_tier = 'isolated_data'
        return result

    monkeypatch.setattr(employee_links, 'validate_employee_invitation', validate_then_isolate)

    def session_count():
        with SessionLocal() as db:
            return db.query(SessionModel).filter(SessionModel.tenant_id == org['organization_id']).count()

    before = session_count()
    with connection_peak():
        response = client.post('/v1/assessment-launch', headers={'x-aiw-org-slug': org['slug']}, json={'token': token})
    assert response.status_code == 409
    assert response.json()['error_code'] == 'isolated_tenant_unsupported'
    assert session_count() == before
