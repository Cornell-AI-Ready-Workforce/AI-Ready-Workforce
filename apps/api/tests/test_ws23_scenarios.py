import pytest
from scenario_bundle_fixtures import SMOKE


def test_library_requires_explicit_provisioning(client, operator_headers):
    response = client.get('/v1/operator/scenarios', headers=operator_headers)
    assert response.status_code == 409
    assert 'create-scenario-library' in response.json()['detail']
    assert response.json()['error_code'] == 'scenario_library_unconfigured'



def test_library_authoring_audits_unconfigured_library(client, operator_headers):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.events import PlatformOperatorAuditLogModel

    response = client.get('/v1/operator/scenario-library/jobs/00000000-0000-0000-0000-000000000000', headers=operator_headers)
    assert response.status_code == 409
    with SessionLocal() as db:
        outcomes = db.scalars(select(PlatformOperatorAuditLogModel.outcome).where(
            PlatformOperatorAuditLogModel.action == 'scenario_library_job_read')).all()
    assert outcomes == ['denied']

@pytest.fixture
def scenario_library(client, operator_headers, admin_headers, library_tenant_id="tenant_a"):
    from app.db.session import SessionLocal
    from app.models.organizations import OrganizationModel
    from helpers import valid_publish_payload
    from test_authored_manifest_generation import _load_script, _TestPipelineClient

    # The public sample is the only authored manifest used in this slice.
    with SessionLocal.begin() as db:
        org = db.get(OrganizationModel, library_tenant_id)
        org.is_scenario_library = True
    imported = _load_script('import_authored_assessment').import_authored_assessment(
        manifest_path=SMOKE / 'manifest.yaml',
        client=_TestPipelineClient(client, admin_headers, unit=SMOKE), poll_deadline_seconds=30,
        poll_interval=0.01, idempotency_suffix=None, review_note='Test curator reviewed public smoke materials.',
    )
    family_id = imported['task_family_id']
    review = client.post(f'/v1/task-families/{family_id}/review', headers=admin_headers,
                         json={'decision': 'approve', 'review_note': 'Reviewed public sample.'})
    assert review.status_code == 200, review.text
    publish = client.post(f'/v1/task-families/{family_id}/publish', headers=admin_headers,
                          json={"governance_policy": valid_publish_payload()["governance_policy"]})
    assert publish.status_code == 200, publish.text
    registration = client.put(f'/v1/operator/scenarios/{family_id}/registration', headers=operator_headers,
                              json={'slug': 'generator-smoke', 'availability': 'all'})
    assert registration.status_code == 200, registration.text
    return family_id


def test_assignment_copies_and_freezes_library_and_rejects_duplicates(client, operator_headers, scenario_library):
    from test_ws23_organizations import create_org
    from app.db.session import SessionLocal
    from app.models.instruments import TaskFamilyModel
    from app.models.assessments import AssessmentRunModel

    org = create_org(client, operator_headers)
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios"
    headers = {**operator_headers, 'Idempotency-Key': 'assignment-one'}
    body = {'scenario_id': scenario_library}
    response = client.post(path, headers=headers, json=body)
    assert response.status_code == 201, response.text
    assigned = response.json()
    assert assigned['task_family_id'] != scenario_library
    assert assigned['task_count'] == 1
    assert assigned['links_issued'] == 0
    assert (assigned['condition_assignment'], assigned['feedback_condition']) == ('fixed', 'ai_feedback')
    with SessionLocal() as db:
        policy = db.get(AssessmentRunModel, assigned['run_id']).policy
        assert policy['condition_assignment'] == 'fixed'
        assert policy['feedback_condition'] == 'ai_feedback'
        assert policy['improvement_bonus'] is False
    assert client.post(path, headers=headers, json=body).json() == assigned
    from uuid import uuid4
    reused = client.post(path, headers=headers, json={'scenario_id': str(uuid4())})
    assert reused.status_code == 409
    assert reused.json()['error_code'] == 'idempotency_key_reused'
    duplicate = client.post(path, headers={**headers, 'Idempotency-Key': 'second'}, json=body)
    assert duplicate.status_code == 409
    assert duplicate.json()['error_code'] == 'scenario_already_assigned'
    detail = client.get('/v1/operator/scenarios/'+scenario_library, headers=operator_headers).json()
    assert detail['organization_name'] is None
    assert detail['organization_slug'] is None
    assert detail['organizations'][0]['slug'] == org['slug']
    with SessionLocal.begin() as db:
        source = db.get(TaskFamilyModel, scenario_library)
        source.version += 1
        source.status = 'generated'
    listing = client.get(path, headers=operator_headers).json()['items']
    assert listing[0]['source_version'] == assigned['source_version']
    other = create_org(client, operator_headers, slug='beta', domain='beta.example')
    draft = client.post(f"/v1/operator/organizations/{other['organization_id']}/scenarios", headers=headers, json=body)
    assert draft.status_code == 409
    assert draft.json()['error_code'] == 'scenario_draft'


def test_restricted_options_and_library_host_are_denied(client, operator_headers, scenario_library):
    from test_ws23_organizations import create_org
    from app.db.session import SessionLocal
    from app.models.organizations import OrganizationModel

    own = create_org(client, operator_headers)
    other = create_org(client, operator_headers, slug='beta', domain='beta.example')
    registration = client.put(f'/v1/operator/scenarios/{scenario_library}/registration', headers=operator_headers,
                              json={'slug': 'generator-smoke', 'availability': 'restricted', 'organization_id': own['organization_id']})
    assert registration.status_code == 200, registration.text
    for path in ('/v1/operator/scenarios', f"/v1/operator/organizations/{own['organization_id']}/scenario-options"):
        item = client.get(path, headers=operator_headers).json()['items'][0]
        assert item['organization_name'] == own['name']
        assert item['organization_slug'] == own['slug']
    assert registration.json()['organization_name'] == own['name']
    assert registration.json()['organization_slug'] == own['slug']
    assert client.get(f"/v1/operator/organizations/{other['organization_id']}/scenario-options", headers=operator_headers).json()['items'] == []
    denied = client.post(f"/v1/operator/organizations/{other['organization_id']}/scenarios", headers={**operator_headers, 'Idempotency-Key':'restricted'}, json={'scenario_id':scenario_library})
    assert denied.status_code == 409
    assert denied.json()['error_code'] == 'scenario_unavailable'
    with SessionLocal() as db:
        slug = db.get(OrganizationModel, 'tenant_a').slug
    assert client.get(f'/v1/tenant/by-slug/{slug}').status_code == 404
    assert client.get(f'/v1/org-portal/public?slug={slug}').status_code == 404


def test_create_library_script_endpoint_is_idempotent_and_has_no_portal(client, operator_headers):
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError
    from app.db.session import SessionLocal
    from app.models.organizations import OrganizationModel
    from test_ws23_organizations import create_org

    created = client.post('/v1/operator/scenario-library', headers=operator_headers)
    assert created.status_code == 200, created.text
    assert client.post('/v1/operator/scenario-library', headers=operator_headers).json() == created.json()
    assert client.get('/v1/operator/scenarios', headers=operator_headers).json() == {'items': []}
    assert client.get('/v1/tenant/by-slug/'+created.json()['slug']).status_code == 404
    other = create_org(client, operator_headers)
    with pytest.raises(IntegrityError), SessionLocal.begin() as db:
        db.get(OrganizationModel, other['organization_id']).is_scenario_library = True
        db.flush()
    with SessionLocal() as db:
        assert len(list(db.scalars(select(OrganizationModel).where(OrganizationModel.is_scenario_library.is_(True))))) == 1


@pytest.mark.parametrize('invalid', ['governance', 'materials'])
def test_assignment_rechecks_publish_gates_without_partial_copy(client, operator_headers, scenario_library, invalid):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.instruments import TaskFamilyModel, SourcePackModel
    from app.models.assessments import AssessmentRunModel
    from test_ws23_organizations import create_org

    org = create_org(client, operator_headers)
    with SessionLocal.begin() as db:
        family = db.get(TaskFamilyModel, scenario_library)
        if invalid == 'governance':
            family.governance_policy = {}
        else:
            pack_id = family.flow_config['attempts'][0]['source_pack_id']
            db.get(SourcePackModel, pack_id).materials = []
    response = client.post(f"/v1/operator/organizations/{org['organization_id']}/scenarios",
        headers={**operator_headers, 'Idempotency-Key': 'bad'}, json={'scenario_id': scenario_library})
    assert response.status_code == 409, response.text
    assert response.json()['error_code'] == 'scenario_publication_invalid'
    with SessionLocal() as db:
        assert db.scalars(select(TaskFamilyModel).where(TaskFamilyModel.tenant_id == org['organization_id'])).all() == []
        assert db.scalars(select(AssessmentRunModel).where(AssessmentRunModel.organization_id == org['organization_id'])).all() == []


def test_reassignment_reuses_frozen_copy_and_run_and_accepts_new_source_version(client, operator_headers, scenario_library):
    from app.db.session import SessionLocal
    from app.models.instruments import TaskFamilyModel
    from test_ws23_organizations import create_org

    org = create_org(client, operator_headers)
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios"
    body = {'scenario_id': scenario_library}
    first = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'one'}, json=body).json()
    assert client.delete(f'{path}/{scenario_library}', headers=operator_headers).status_code == 200
    headers = {**operator_headers, 'Idempotency-Key': 'two'}
    restored = client.post(path, headers=headers, json=body)
    assert restored.status_code == 201, restored.text
    for key in ('task_family_id', 'run_id', 'source_version'):
        assert restored.json()[key] == first[key]
    assert restored.json()['id'] != first['id']  # Preserve removal and retry history.
    assert client.post(path, headers={**operator_headers, 'Idempotency-Key': 'one'}, json=body).json()['id'] == first['id']
    assert restored.json()['removed_at'] is None
    assert client.post(path, headers=headers, json=body).json() == restored.json()
    assert client.delete(f'{path}/{scenario_library}', headers=operator_headers).status_code == 200
    with SessionLocal.begin() as db:
        db.get(TaskFamilyModel, scenario_library).version += 1
    changed = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'three'}, json=body)
    assert changed.status_code == 201, changed.text
    assert changed.json()['source_version'] == first['source_version'] + 1
    assert changed.json()['run_id'] != first['run_id']
    assert changed.json()['task_family_id'] != first['task_family_id']


def library_copy(scenario_library):
    """A second library family with the same content, for catalog-level checks."""
    from uuid import UUID
    from app.db.session import SessionLocal
    from app.repositories.family_content import load_family_content
    from app.services.scenarios import _copy_content
    from app.repositories.store import store

    with SessionLocal.begin() as db:
        content = load_family_content(store, db, UUID(scenario_library), tenant_id='tenant_a')
        return str(_copy_content(db, content, 'tenant_a'))


def test_registration_refuses_a_slug_another_family_holds(client, operator_headers, scenario_library):
    other = library_copy(scenario_library)
    taken = client.put(f'/v1/operator/scenarios/{other}/registration', headers=operator_headers,
                       json={'slug': 'generator-smoke', 'availability': 'all'})
    assert taken.status_code == 409, taken.text
    assert taken.json()['error_code'] == 'scenario_slug_taken'
    assert client.get(f'/v1/operator/scenarios/{other}', headers=operator_headers).json()['registered'] is False


def retire(client, operator_headers, family_id):
    return client.post(f'/v1/operator/scenario-library/task-families/{family_id}/retire', headers=operator_headers)


def test_retired_scenario_leaves_the_picker_and_keeps_existing_assignments(client, operator_headers, scenario_library):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.events import PlatformOperatorAuditLogModel
    from app.models.instruments import TaskFamilyModel
    from test_ws23_employee_links import upload_employees
    from test_ws23_organizations import create_org

    holder = create_org(client, operator_headers)
    path = f"/v1/operator/organizations/{holder['organization_id']}/scenarios"
    body = {'scenario_id': scenario_library}
    assert client.post(path, headers={**operator_headers, 'Idempotency-Key': 'before'}, json=body).status_code == 201

    retired = retire(client, operator_headers, scenario_library)
    assert retired.status_code == 200, retired.text
    assert retired.json()['status'] == 'retired'
    assert retire(client, operator_headers, scenario_library).json()['status'] == 'retired'
    with SessionLocal() as db:
        assert db.get(TaskFamilyModel, scenario_library).template_lifecycle_status == 'archived'
        outcomes = db.scalars(select(PlatformOperatorAuditLogModel.outcome).where(
            PlatformOperatorAuditLogModel.action == 'scenario_library_retire')).all()
    assert outcomes == ['success', 'success']
    assert client.get('/v1/operator/scenarios', headers=operator_headers).json()['items'][0]['status'] == 'retired'

    other = create_org(client, operator_headers, slug='beta', domain='beta.example')
    for org in (holder, other):
        options = client.get(f"/v1/operator/organizations/{org['organization_id']}/scenario-options", headers=operator_headers)
        assert options.json()['items'] == []
    refused = client.post(f"/v1/operator/organizations/{other['organization_id']}/scenarios",
                          headers={**operator_headers, 'Idempotency-Key': 'after'}, json=body)
    assert refused.status_code == 409
    assert refused.json()['error_code'] == 'scenario_retired'

    # The holder keeps its assignment, run and employee links.
    assert [row['scenario_id'] for row in client.get(path, headers=operator_headers).json()['items']] == [scenario_library]
    uploaded = upload_employees(client, operator_headers, holder, scenario_library)
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()['links_issued'] == 1
    # A removed assignment cannot come back once the scenario is retired.
    assert client.delete(f'{path}/{scenario_library}', headers=operator_headers).status_code == 200
    again = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'again'}, json=body)
    assert again.status_code == 409
    assert again.json()['error_code'] == 'scenario_retired'


def test_retire_refuses_a_draft_and_a_family_outside_the_library(client, operator_headers, scenario_library):
    from app.db.session import SessionLocal
    from app.models.instruments import TaskFamilyModel
    from test_ws23_organizations import create_org

    org = create_org(client, operator_headers)
    copy = client.post(f"/v1/operator/organizations/{org['organization_id']}/scenarios",
                       headers={**operator_headers, 'Idempotency-Key': 'copy'}, json={'scenario_id': scenario_library}).json()
    # An organization's assigned copy is not a library family, whatever id the caller sends.
    assert retire(client, operator_headers, copy['task_family_id']).status_code == 404
    with SessionLocal.begin() as db:
        assert db.get(TaskFamilyModel, copy['task_family_id']).template_lifecycle_status == 'active'
        db.get(TaskFamilyModel, scenario_library).status = 'approved'
    draft = retire(client, operator_headers, scenario_library)
    assert draft.status_code == 409
    assert draft.json()['error_code'] == 'scenario_not_published'
    with SessionLocal() as db:
        assert db.get(TaskFamilyModel, scenario_library).template_lifecycle_status == 'active'


def preview(client, operator_headers, family_id):
    return client.post(f'/v1/operator/scenario-library/task-families/{family_id}/preview-session', headers=operator_headers)


def test_operator_preview_opens_a_library_preview_session_with_a_candidate_token(client, operator_headers, scenario_library):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.organizations import OrganizationModel
    from app.models.events import PlatformOperatorAuditLogModel

    response = preview(client, operator_headers, scenario_library)
    assert response.status_code == 201, response.text
    launch = response.json()
    assert launch['is_preview'] is True and launch['run_id'] is None
    assert launch['session_start_url'] == f"/session/{launch['session_id']}/start"
    with SessionLocal() as db:
        assert launch['organization_slug'] == db.get(OrganizationModel, 'tenant_a').slug
        outcomes = db.scalars(select(PlatformOperatorAuditLogModel.outcome).where(
            PlatformOperatorAuditLogModel.action == 'scenario_library_preview')).all()
    assert outcomes == ['success']
    # The minted token opens that preview session as its candidate, in the library tenant.
    session = client.get(f"/v1/sessions/{launch['session_id']}", headers={
        'Authorization': f"Bearer {launch['access_token']}", 'X-AIW-Org-Slug': launch['organization_slug']})
    assert session.status_code == 200, session.text
    assert session.json()['organization_id'] == 'tenant_a'
    # Retired scenarios stay previewable.
    assert retire(client, operator_headers, scenario_library).status_code == 200
    assert preview(client, operator_headers, scenario_library).status_code == 201


def test_operator_preview_is_limited_to_library_families(client, operator_headers, scenario_library):
    from test_ws23_organizations import create_org

    org = create_org(client, operator_headers)
    copy = client.post(f"/v1/operator/organizations/{org['organization_id']}/scenarios",
                       headers={**operator_headers, 'Idempotency-Key': 'copy'}, json={'scenario_id': scenario_library}).json()
    response = preview(client, operator_headers, copy['task_family_id'])
    assert response.status_code == 404, response.text
    assert 'access_token' not in response.text
