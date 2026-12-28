import pytest
from fastapi import HTTPException


@pytest.mark.parametrize("content", [
    b"email,name\r\n ALICE@acme.example ,Alice\r\nbob@acme.example,Bob\r\n",
    b"\xef\xbb\xbfALICE@acme.example\nbob@acme.example\n",
], ids=["header", "headerless-bom"])
def test_employee_csv_normalizes_preserves_order_and_accepts_both_formats(content):
    from app.services.employee_links import parse_employee_csv

    assert parse_employee_csv(content) == ["alice@acme.example", "bob@acme.example"]


@pytest.mark.parametrize("content,row", [
    (b"email\nvalid@acme.example\nnot-an-email\n", 2),
    (b"email,name\nvalid@acme.example\n", 1),
    (b'email\n"unfinished@acme.example\n', 1),
    (b"email\nsecret@acme.example extra\n", 1),
    (b"email\n\n", 1),
    (b"name,email,email\n", None),
    (b"valid@acme.example\nnot-an-email\n", 2),
    (b'email,name\nvalid@acme.example,"two\nlines"\ninvalid,Name\n', 2),
], ids=["bad-email", "missing-column", "unclosed-quote", "space", "blank", "duplicate-header", "headerless", "multiline"])
def test_employee_csv_rejects_malformed_rows_without_echoing_email(content, row):
    from app.services.employee_links import parse_employee_csv

    with pytest.raises(HTTPException) as error:
        parse_employee_csv(content)
    assert error.value.status_code == 422
    assert error.value.detail['error_code'] == ('employee_csv_invalid_header' if row is None else 'employee_csv_invalid')
    if row is None:
        assert 'row' not in error.value.detail
    else:
        assert error.value.detail['row'] == row
    assert "@" not in str(error.value.detail)




def test_employee_csv_accepts_ten_thousand_data_rows():
    from app.services.employee_links import parse_employee_csv

    assert len(parse_employee_csv(b"email\n" + b"a@acme.example\n" * 10000)) == 10000


@pytest.fixture
def employee_invitation(client, admin_headers):
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel
    from app.models.organizations import OrganizationModel
    from test_assessment_run_lifecycle import _add_participant, _create_run, _token

    run = _create_run(client, admin_headers)
    participant = _add_participant(client, admin_headers, run["id"])
    with SessionLocal.begin() as db:
        row = db.get(AssessmentParticipantModel, participant["id"])
        row.launch_metadata = {**row.launch_metadata, "employee_link": True}
        slug = db.get(OrganizationModel, row.organization_id).slug
    return run, participant, _token(participant), slug


def test_employee_inspection_is_read_only_and_omits_candidate_identity(client, employee_invitation):
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel

    _, participant, token, slug = employee_invitation
    responses = [client.post("/v1/employee-links/inspect", json={"token": token}, headers={"x-aiw-org-slug": slug}) for _ in range(2)]
    assert responses[0].status_code == 200, responses[0].text
    assert responses[0].json() == responses[1].json()
    assert responses[0].json()["organization"]["slug"] == slug
    assert "no-store" in responses[0].headers["cache-control"]
    assert "lifecycle@example.test" not in responses[0].text
    assert token not in responses[0].text
    with SessionLocal() as db:
        row = db.get(AssessmentParticipantModel, participant["id"])
        assert row.session_id is None
        assert row.launched_at is None


@pytest.mark.parametrize('invalid,expected', [('wrong-host', 404), ('wrong-tier', 409)])
def test_employee_launch_checks_host_and_tier_before_revocation(client, employee_invitation, invalid, expected):
    from datetime import datetime, timezone
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel
    from app.models.organizations import TenantConfigModel

    _, participant, token, slug = employee_invitation
    with SessionLocal.begin() as db:
        row = db.get(AssessmentParticipantModel, participant['id'])
        row.revoked_at = datetime.now(timezone.utc)
        if invalid == 'wrong-tier':
            db.get(TenantConfigModel, row.organization_id).isolation_tier = 'isolated_data'
    response = client.post('/v1/assessment-launch', json={'token': token},
                           headers={'x-aiw-org-slug': 'foreign' if invalid == 'wrong-host' else slug})
    assert response.status_code == expected, response.text
    if expected == 409:
        assert response.json()['error_code'] == 'isolated_tenant_unsupported'
    with SessionLocal() as db:
        row = db.get(AssessmentParticipantModel, participant['id'])
        assert row.session_id is None
        assert row.launched_at is None


def test_employee_launch_holds_tier_lock_during_session_write(client, employee_invitation):
    from sqlalchemy import event, select
    from sqlalchemy.exc import OperationalError
    from app.db.session import engine
    from app.models.organizations import TenantConfigModel

    _, participant, token, slug = employee_invitation
    checked = []

    def check_lock(_connection, _cursor, statement, _parameters, _context, _executemany):
        if not statement.startswith('INSERT INTO sessions '):
            return
        # An independent registry writer must be excluded by the launch's own
        # transaction, after its invitation validation session has closed.
        with engine.connect() as contender:
            with pytest.raises(OperationalError) as error:
                contender.execute(select(TenantConfigModel.tenant_id).where(
                    TenantConfigModel.tenant_id == participant['organization_id']).with_for_update(nowait=True))
            assert error.value.orig.sqlstate == '55P03'
        checked.append(True)

    event.listen(engine, 'before_cursor_execute', check_lock)
    try:
        response = client.post('/v1/assessment-launch', json={'token': token}, headers={'x-aiw-org-slug': slug})
    finally:
        event.remove(engine, 'before_cursor_execute', check_lock)
    assert response.status_code == 201, response.text
    assert checked == [True]


@pytest.mark.parametrize("invalid", ["expired", "revoked", "closed", "wrong-host", "missing-host", "not-employee"])
def test_employee_inspection_rejects_invalid_links(client, employee_invitation, invalid):
    from datetime import datetime, timedelta, timezone

    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel, AssessmentRunModel

    run, participant, token, slug = employee_invitation
    with SessionLocal.begin() as db:
        row = db.get(AssessmentParticipantModel, participant["id"])
        if invalid == "expired":
            row.launch_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        elif invalid == "revoked":
            row.revoked_at = datetime.now(timezone.utc)
        elif invalid == "closed":
            db.get(AssessmentRunModel, run["id"]).status = "closed"
        elif invalid == "not-employee":
            row.launch_metadata = {"candidate_id": row.launch_metadata["candidate_id"]}
    host = {} if invalid == "missing-host" else {"x-aiw-org-slug": "foreign" if invalid == "wrong-host" else slug}
    response = client.post("/v1/employee-links/inspect", json={"token": token}, headers=host)
    assert response.status_code == 404, response.text
    with SessionLocal() as db:
        assert db.get(AssessmentParticipantModel, participant["id"]).session_id is None


@pytest.mark.parametrize("status", ["suspended", "archived"])
def test_inactive_organization_refuses_new_starts_and_keeps_started_sessions(
    client, admin_headers, operator_headers, employee_invitation, status
):
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel
    from test_assessment_run_lifecycle import _add_participant, _token

    run, participant, started_token, slug = employee_invitation
    unstarted = _add_participant(client, admin_headers, run["id"])
    with SessionLocal.begin() as db:
        row = db.get(AssessmentParticipantModel, unstarted["id"])
        row.launch_metadata = {**row.launch_metadata, "employee_link": True}
    host = {"x-aiw-org-slug": slug}
    started = client.post("/v1/assessment-launch", json={"token": started_token}, headers=host)
    assert started.status_code == 201, started.text
    patched = client.patch(f"/v1/operator/organizations/{participant['organization_id']}",
                           headers=operator_headers, json={"status": status})
    assert patched.status_code == 200, patched.text
    for path in ("/v1/employee-links/inspect", "/v1/assessment-launch"):
        refused = client.post(path, json={"token": _token(unstarted)}, headers=host)
        assert refused.status_code == 409, refused.text
        assert refused.json()["error_code"] == f"organization_{status}"
    with SessionLocal() as db:
        assert db.get(AssessmentParticipantModel, unstarted["id"]).session_id is None
    resumed = client.post("/v1/assessment-launch", json={"token": started_token}, headers=host)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["session_id"] == started.json()["session_id"]


def test_suspension_committed_after_validation_refuses_the_session_claim(
    client, operator_headers, employee_invitation, monkeypatch
):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel
    from app.models.sessions import SessionModel
    from app.services import employee_links

    _, participant, token, slug = employee_invitation
    validate = employee_links.validate_employee_invitation

    def validate_then_suspend(payload, org_slug):
        result = validate(payload, org_slug)
        # The operator suspends after validation and before the launch claims a session.
        patched = client.patch(f"/v1/operator/organizations/{participant['organization_id']}",
                               headers=operator_headers, json={"status": "suspended"})
        assert patched.status_code == 200, patched.text
        return result

    monkeypatch.setattr(employee_links, "validate_employee_invitation", validate_then_suspend)
    refused = client.post("/v1/assessment-launch", json={"token": token}, headers={"x-aiw-org-slug": slug})
    assert refused.status_code == 409, refused.text
    assert refused.json()["error_code"] == "organization_suspended"
    with SessionLocal() as db:
        row = db.get(AssessmentParticipantModel, participant["id"])
        assert row.session_id is None
        statuses = db.scalars(select(SessionModel.status).where(
            SessionModel.candidate_id == row.launch_metadata["candidate_id"])).all()
    # The session written before the claim is voided, never handed out.
    assert statuses == ["void"]


from test_ws23_scenarios import scenario_library as scenario_library


@pytest.fixture
def employee_assignment(client, operator_headers, scenario_library):
    from test_ws23_organizations import create_org

    org = create_org(client, operator_headers)
    response = client.post(f"/v1/operator/organizations/{org['organization_id']}/scenarios",
        headers={**operator_headers, 'Idempotency-Key': 'assign'}, json={'scenario_id': scenario_library})
    assert response.status_code == 201, response.text
    return org, response.json()


def upload_employees(client, headers, org, scenario_id, content=b'email\na@acme.example\n', key='upload'):
    return client.post(f"/v1/operator/organizations/{org['organization_id']}/employee-uploads",
        headers={**headers, 'Idempotency-Key': key}, data={'scenario_id': scenario_id},
        files={'file': ('staff.csv', content, 'text/csv')})


def test_upload_dedup_retry_download_and_removal_preserve_links(client, operator_headers, employee_assignment):
    import csv
    import io
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel

    org, assignment = employee_assignment
    scenario_id = assignment['scenario_id']
    body = b'email\n A@acme.example \na@acme.example\nother@foreign.example\nb@acme.example\n'
    response = upload_employees(client, operator_headers, org, scenario_id, body)
    assert response.status_code == 201, response.text
    batch = response.json()
    assert (batch['links_issued'], batch['skipped_duplicate_count'], batch['skipped_other_domain_count']) == (2, 1, 1)
    assert 'skipped' not in batch
    listed = client.get(f"/v1/operator/organizations/{org['organization_id']}/employee-uploads", headers=operator_headers).json()['items']
    assert listed == [batch]
    assert batch['scenario_id'] == scenario_id
    assert upload_employees(client, operator_headers, org, scenario_id, body).json() == batch
    conflict = upload_employees(client, operator_headers, org, scenario_id, b'c@acme.example\n')
    assert conflict.status_code == 409
    assert conflict.json()['error_code'] == 'idempotency_key_reused'
    second = upload_employees(client, operator_headers, org, scenario_id, b'a@acme.example\nc@acme.example\nc@acme.example\nx@foreign.example\nx@foreign.example\n', key='two')
    assert (second.json()['links_issued'], second.json()['skipped_duplicate_count'], second.json()['skipped_other_domain_count']) == (1, 2, 2)
    download = f"/v1/operator/organizations/{org['organization_id']}/employee-uploads/{batch['id']}/links.csv"
    first = client.get(download, headers=operator_headers)
    assert first.status_code == 200, first.text
    assert client.get(download, headers=operator_headers).content == first.content
    rows = list(csv.DictReader(io.StringIO(first.text)))
    assert [row['email'] for row in rows] == ['a@acme.example', 'b@acme.example']
    detail = client.get(f"/v1/operator/organizations/{org['organization_id']}", headers=operator_headers).json()
    assert detail['assigned_scenario_count'] == 1
    assert detail['assigned_scenarios'][0]['links_issued'] == 3
    assert detail['assigned_scenarios'][0]['task_count'] == 1
    token = rows[0]['link'].rsplit('/', 1)[1]
    assert '/l/' in rows[0]['link']
    with SessionLocal() as db:
        assert db.query(AssessmentParticipantModel).filter_by(run_id=assignment['run_id']).count() == 3
    no_links = upload_employees(client, operator_headers, org, scenario_id, b'a@acme.example\nx@foreign.example\n', key='zero')
    assert no_links.status_code == 201
    assert (no_links.json()['links_issued'], no_links.json()['skipped_duplicate_count'], no_links.json()['skipped_other_domain_count']) == (0, 1, 1)
    assert upload_employees(client, operator_headers, org, scenario_id, b'a@acme.example\nx@foreign.example\n', key='zero').json() == no_links.json()
    removed = client.delete(f"/v1/operator/organizations/{org['organization_id']}/scenarios/{scenario_id}", headers=operator_headers)
    assert removed.status_code == 200, removed.text
    rejected = upload_employees(client, operator_headers, org, scenario_id, key='removed')
    assert rejected.status_code == 409
    assert rejected.json()['error_code'] == 'scenario_not_assigned'
    again = client.delete(f"/v1/operator/organizations/{org['organization_id']}/scenarios/{scenario_id}", headers=operator_headers)
    assert again.status_code == 404
    assert again.json()['error_code'] == 'scenario_assignment_not_found'
    assert client.post('/v1/employee-links/inspect', headers={'x-aiw-org-slug': org['slug']}, json={'token': token}).status_code == 200


def test_upload_failure_rolls_back_participants_batch_links_and_audit(client, operator_headers, employee_assignment, monkeypatch):
    from app.services import employee_links
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel, EmployeeUploadBatchModel, EmployeeLinkModel

    org, assignment = employee_assignment
    def fail(*args, **kwargs):
        raise RuntimeError('audit unavailable')
    monkeypatch.setattr(employee_links, 'append_operator_audit_in_session', fail)
    with pytest.raises(RuntimeError, match='audit unavailable'):
        upload_employees(client, operator_headers, org, assignment['scenario_id'])
    with SessionLocal() as db:
        assert db.query(EmployeeUploadBatchModel).count() == 0
        assert db.query(EmployeeLinkModel).count() == 0
        assert db.query(AssessmentParticipantModel).count() == 0


def test_download_detects_changed_token_and_upload_logs_omit_emails(client, operator_headers, employee_assignment, caplog):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel
    from app.models.events import AuditLogModel

    org, assignment = employee_assignment
    batch = upload_employees(client, operator_headers, org, assignment['scenario_id']).json()
    assert 'a@acme.example' not in caplog.text
    with SessionLocal.begin() as db:
        assert 'a@acme.example' not in str([row.metadata_json for row in db.scalars(select(AuditLogModel))])
        participant = db.scalar(select(AssessmentParticipantModel).where(AssessmentParticipantModel.run_id == assignment['run_id']))
        participant.launch_token_hash = 'f' * 64
    response = client.get(f"/v1/operator/organizations/{org['organization_id']}/employee-uploads/{batch['id']}/links.csv", headers=operator_headers)
    assert response.status_code == 409
    assert 'a@acme.example' not in response.text


def test_two_thousand_employee_rows_have_bounded_statement_count(client, operator_headers, employee_assignment):
    from sqlalchemy import event, select, func
    from app.db.session import engine, SessionLocal
    from app.models.assessments import AssessmentParticipantModel, EmployeeLinkModel

    org, assignment = employee_assignment
    statements = []
    def count_statement(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.split(None, 1)[0])
    event.listen(engine, 'before_cursor_execute', count_statement)
    try:
        response = upload_employees(client, operator_headers, org, assignment['scenario_id'],
            ('email\n' + ''.join(f'person{i}@acme.example\n' for i in range(2000))).encode())
    finally:
        event.remove(engine, 'before_cursor_execute', count_statement)
    assert response.status_code == 201, response.text
    assert response.json()['links_issued'] == 2000
    # Includes HTTP auth, organization lookup and both audits, as well as intake.
    assert len(statements) < 80, (len(statements), {verb: statements.count(verb) for verb in set(statements)})
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(EmployeeLinkModel)) == 2000
        participants = list(db.scalars(select(AssessmentParticipantModel)))
        assert len(participants) == 2000
        assert all(p.launch_metadata['employee_link'] for p in participants)
        assert all((p.launch_expires_at - p.created_at).days == 14 for p in participants)


@pytest.mark.parametrize('base_url,origin', [('https://app.example.org', 'https://acme.example.org'), ('http://localhost:3024', 'http://acme.localhost:3024')])
def test_employee_download_and_inspection_use_configured_org_origin(client, operator_headers, employee_assignment, monkeypatch, base_url, origin):
    import csv
    import io
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), 'app_base_url', base_url)
    org, assignment = employee_assignment
    batch = upload_employees(client, operator_headers, org, assignment['scenario_id']).json()
    response = client.get(f"/v1/operator/organizations/{org['organization_id']}/employee-uploads/{batch['id']}/links.csv", headers=operator_headers)
    link = next(csv.DictReader(io.StringIO(response.text)))['link']
    assert link.startswith(origin + '/l/')
    inspected = client.post('/v1/employee-links/inspect', headers={'x-aiw-org-slug': org['slug']}, json={'token': link.rsplit('/', 1)[1]})
    assert inspected.status_code == 200, inspected.text
    assert inspected.json()['org_portal_url'] == origin


@pytest.mark.parametrize('content,status,code', [
    (b'x' * (1024 * 1024 + 1), 413, 'employee_csv_too_large'),
    (b'email\n' + b'a@acme.example\n' * 10001, 413, 'employee_csv_too_many_rows'),
    (b'name,department\nAlice,Ops\n', 422, 'employee_csv_invalid_header'),
    (b'', 422, 'employee_csv_no_rows'),
    (b'email\n', 422, 'employee_csv_no_rows'),
    (b'email\n\xff\n', 422, 'employee_csv_invalid'),
], ids=['bytes', 'rows', 'missing-header', 'empty', 'header-only', 'encoding'])
def test_employee_csv_errors_have_stable_codes(content, status, code):
    from app.services.employee_links import parse_employee_csv

    with pytest.raises(HTTPException) as caught:
        parse_employee_csv(content)
    assert caught.value.status_code == status
    assert caught.value.detail['error_code'] == code
    assert '@' not in caught.value.detail['detail']


def test_upload_api_codes_csv_run_and_domain_errors(client, operator_headers, employee_assignment):
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentRunModel
    from app.models.organizations import OrganizationModel

    org, assignment = employee_assignment
    invalid = upload_employees(client, operator_headers, org, assignment['scenario_id'], b'email\nprivate@acme.example extra\n')
    assert invalid.status_code == 422
    assert invalid.json()['error_code'] == 'employee_csv_invalid'
    assert invalid.json()['row'] == 1
    assert 'private@acme.example' not in invalid.text
    invalid_name = client.post(f"/v1/operator/organizations/{org['organization_id']}/employee-uploads",
        headers={**operator_headers, 'Idempotency-Key': 'name'}, data={'scenario_id': assignment['scenario_id']},
        files={'file': ('x' * 256 + '.csv', b'a@acme.example\n', 'text/csv')})
    assert invalid_name.status_code == 422
    assert invalid_name.json()['error_code'] == 'employee_csv_invalid_file_name'
    with SessionLocal.begin() as db:
        db.get(AssessmentRunModel, assignment['run_id']).status = 'closed'
    closed = upload_employees(client, operator_headers, org, assignment['scenario_id'])
    assert closed.status_code == 409
    assert closed.json()['error_code'] == 'assessment_run_closed'
    with SessionLocal.begin() as db:
        organization = db.get(OrganizationModel, org['organization_id'])
        organization.staff_auth_mode = 'sso'
        organization.allowed_email_domain = None
    unconfigured = upload_employees(client, operator_headers, org, assignment['scenario_id'])
    assert unconfigured.status_code == 409
    assert unconfigured.json()['error_code'] == 'employee_domain_unconfigured'


def test_dev_cleanup_keeps_registration_and_removes_assignment_and_upload(client, operator_headers, employee_assignment):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.assessments import (
        ScenarioRegistrationModel,
        ScenarioAssignmentModel,
        EmployeeUploadBatchModel,
        EmployeeLinkModel,
    )
    from app.models.organizations import (
        OrganizationModel,
    )
    from app.services.dev_org_cleanup import cleanup_dev_organizations

    org, assignment = employee_assignment
    uploaded = upload_employees(client, operator_headers, org, assignment['scenario_id'])
    assert uploaded.status_code == 201, uploaded.text
    cleanup_dev_organizations(dry_run=True)
    with SessionLocal() as db:
        assert db.get(ScenarioRegistrationModel, assignment['scenario_id']) is not None
        assert db.get(EmployeeUploadBatchModel, uploaded.json()['id']) is not None
    cleanup_dev_organizations(dry_run=False)
    with SessionLocal() as db:
        registration = db.get(ScenarioRegistrationModel, assignment['scenario_id'])
        assert registration is not None
        for model in (ScenarioAssignmentModel, EmployeeUploadBatchModel, EmployeeLinkModel):
            assert db.scalars(select(model)).all() == []
        assert set(db.scalars(select(OrganizationModel.id))) == {'org_aiw-demo', registration.library_tenant_id}
