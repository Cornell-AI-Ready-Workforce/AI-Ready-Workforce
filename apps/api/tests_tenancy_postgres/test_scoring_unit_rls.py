"""A scoring unit in an assigned organization copy stays in that organization under the runtime role (L537)."""

import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_another_organization_cannot_read_or_change_the_unit_of_an_assigned_copy(runtime_role_url):
    script = textwrap.dedent("""
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from sqlalchemy import select, update
        from app.main import app
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.session import SessionLocal
        from app.models.instruments import TaskFamilyModel
        from app.schemas.scoring_units import ScoringUnit
        from scenario_bundle_fixtures import BUNDLES, SMOKE
        from scripts import aiw_ops  # noqa: F401 (puts aiw_ops_lib on the path)
        from aiw_ops_lib.scenario_bundles import read_folder
        from test_ws23_organizations import create_org
        from test_ws23_staff_auth import add_staff, bearer, complete

        client = TestClient(app)
        token = client.post('/v1/auth/operator-token', json={'email':'operator@cornell.edu','password':'operator-password-test'})
        assert token.status_code == 201, token.text
        headers = {'Authorization': 'Bearer ' + token.json()['access_token']}
        library = client.post('/v1/operator/scenario-library', headers=headers).json()['organization_id']
        suffix = uuid4().hex[:8]

        def organization_with_staff(slug):
            domain = f'{slug}.example'
            org = create_org(client, headers, slug=slug, domain=domain)
            link = add_staff(client, headers, org, email=f'admin@{domain}')
            return org['organization_id'], bearer(complete(client, link, slug), slug)

        org_a, staff_a = organization_with_staff('unit-a-' + suffix)
        org_b, staff_b = organization_with_staff('unit-b-' + suffix)
        # The generator-smoke seed with its own unit: assignment checks that the unit fits the family (L535).
        seed = read_folder(SMOKE)
        imported = client.post(BUNDLES + '/import', headers={**headers, 'Idempotency-Key': uuid4().hex}, json={
            'slug': 'unit-' + suffix, 'availability': 'restricted', 'organization_id': org_a, 'bundle': seed})
        assert imported.status_code == 201, imported.text
        scenario_id = imported.json()['scenario_id']
        unit = ScoringUnit.model_validate(seed['scoring']).model_dump(mode='json')

        def scoped(tenant, actor, work):
            with with_principal(PrincipalContext(tenant_id=tenant, user_id='check', actor_type=actor)), SessionLocal() as db:
                result = work(db)
                db.commit()
                return result

        def set_unit(family_id, value):
            return lambda db: db.execute(update(TaskFamilyModel).where(TaskFamilyModel.id == family_id)
                                         .values(scoring_config=value)).rowcount

        def read_unit(family_id):
            return lambda db: list(db.scalars(select(TaskFamilyModel.scoring_config).where(TaskFamilyModel.id == family_id)))

        # The library family holds the unit, as an import or the Recovery Day one-shot writes it.
        assert scoped(library, 'operator', set_unit(scenario_id, unit)) == 1
        assigned = client.post(f'/v1/operator/organizations/{org_a}/scenarios',
            headers={**headers, 'Idempotency-Key': uuid4().hex}, json={'scenario_id': scenario_id})
        assert assigned.status_code == 201, assigned.text
        copy_id = assigned.json()['task_family_id']

        dashboard = '/v1/org-portal/dashboard'
        window = {'group': f'scn:{scenario_id}', 'range': 7}
        response = client.get(dashboard, headers=staff_a, params=window)
        assert response.status_code == 200, response.text
        report = response.json()
        assert report['group'] == window['group']
        assert report['totals']['invited'] == 0
        assert report['people_scored'] == {'task_1': 0, 'task_2': 0, 'both': 0}
        assert [item['key'] for item in report['dimensions']] == [
            'delegation', 'description', 'discernment', 'diligence', 'adaptive_flexibility',
        ]
        own = client.get(dashboard, headers=staff_b)
        assert own.status_code == 200, own.text
        assert [group['id'] for group in own.json()['groups']] == ['all']
        foreign = client.get(dashboard, headers=staff_b, params=window)
        assert foreign.status_code == 404, foreign.text

        assert scoped(org_a, 'staff', read_unit(copy_id)) == [unit]
        for tenant, actor in ((org_b, 'staff'), (org_b, 'operator'), (library, 'staff'), ('', 'staff')):
            assert scoped(tenant, actor, read_unit(copy_id)) == [], (tenant, actor)
            assert scoped(tenant, actor, set_unit(copy_id, {})) == 0, (tenant, actor)
        # Organization A staff cannot see or change the library unit either.
        assert scoped(org_a, 'staff', read_unit(scenario_id)) == []
        assert scoped(org_a, 'staff', set_unit(scenario_id, {})) == 0
        assert scoped(org_a, 'staff', read_unit(copy_id)) == [unit]
        assert scoped(library, 'operator', read_unit(scenario_id)) == [unit]

        print('assigned copy unit isolated', copy_id)
    """)
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_SKIP_STARTUP_PROBE": "false",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_PLATFORM_OPERATOR_EMAILS": '["operator@cornell.edu"]',
        "AIW_PLATFORM_OPERATOR_PASSWORD": "operator-password-test",
        "AIW_APP_BASE_URL": "http://localhost:3024",
        "AIW_MODEL_PROVIDER": "smoke",
        "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests")),
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout.strip())
