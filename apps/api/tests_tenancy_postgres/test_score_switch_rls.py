"""Promotion and reversal cannot reach a foreign session through the runtime role."""

import json
import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest
from tests.recovery_day_sql_scope import scoped_sql
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.engine import make_url
import psycopg

from app.models.entities import ReportModel, ScoreResultModel
from app.models.instruments import TaskFamilyModel
from app.models.sessions import SessionModel
from app.models.assessments import AssessmentParticipantModel
from sqlalchemy import inspect
from tests_tenancy_postgres.test_score_version_import_rls import _served_session, _visible_runs

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_promote_and_reverse_refuse_foreign_rows_and_keep_forced_rls(runtime_role_url, owner_engine, runtime_engine):
    own_tenant, foreign_tenant = f"switch_a_{uuid4().hex[:8]}", f"switch_b_{uuid4().hex[:8]}"
    own, own_family = _served_session(owner_engine, own_tenant)
    foreign, foreign_family = _served_session(owner_engine, foreign_tenant)
    with sessionmaker(bind=owner_engine).begin() as db:
        families = []
        for sid, family_id in ((own, own_family), (foreign, foreign_family)):
            family = db.get(TaskFamilyModel, family_id)
            new_id = str(uuid4())
            values = {attr.key: getattr(family, attr.key) for attr in inspect(TaskFamilyModel).column_attrs}
            db.add(TaskFamilyModel(**{**values, "id": new_id}))
            db.flush()
            db.get(SessionModel, sid).task_family_id = new_id
            db.scalar(select(AssessmentParticipantModel).where(AssessmentParticipantModel.session_id == sid)).task_family_id = new_id
            families.append(new_id)
        own_family, foreign_family = families
        for sid, tenant in ((own, own_tenant), (foreign, foreign_tenant)):
            score = db.scalar(select(ScoreResultModel).where(ScoreResultModel.session_id == sid))
            db.add(ReportModel(session_id=sid, tenant_id=tenant,
                payload={"session_id": sid, "score_result": {"id": score.id, "scoring_protocol": "moves_v1"}}))
    script = textwrap.dedent(f"""
        from fastapi.testclient import TestClient
        from sqlalchemy import text
        from app.main import app
        from app.db.router import get_session_for_tenant
        from app.core.principal_context import PrincipalContext, with_principal
        from app.services.org_directory import ensure_organization
        from app.services.recovery_day_v3 import recovery_day_v3_pins
        from test_score_version_import import bundle, entry
        from scripts.check_migration_head import main

        assert main() == 0
        own_tenant, foreign_tenant = {own_tenant!r}, {foreign_tenant!r}
        ensure_organization(own_tenant)
        ensure_organization(foreign_tenant)
        client = TestClient(app)
        login = client.post('/v1/auth/operator-token', json={{'email': 'operator@cornell.edu',
                                                               'password': 'operator-password-test'}})
        headers = {{'Authorization': 'Bearer ' + login.json()['access_token']}}
        base = '/v1/operator/organizations/' + own_tenant + '/score-versions/'
        chunk = bundle([entry({own!r})], [{own_family!r}])
        chunk['version_label'] = 'recovery_day_v3'
        chunk['pins'].update(recovery_day_v3_pins())
        response = client.post(base + 'import', params={{'dry_run': False}}, json=chunk, headers=headers)
        assert response.status_code == 200, response.text
        own_body = {{'session_ids': [{own!r}], 'version_label': 'recovery_day_v3', 'family_ids': [{own_family!r}]}}
        foreign_body = {{'session_ids': [{foreign!r}], 'version_label': 'recovery_day_v3',
                         'family_ids': [{foreign_family!r}]}}
        for route, body in [('promote', foreign_body), ('reverse', {{'session_ids': [{foreign!r}]}})]:
            for dry_run in (True, False):
                response = client.post(base + route, params={{'dry_run': dry_run}}, json=body, headers=headers)
                assert response.status_code == 409, response.text
                assert response.json()['error_code'] == 'score_switch_session_not_found', response.text
        response = client.post(base + 'promote', params={{'dry_run': False}}, json=own_body, headers=headers)
        assert response.status_code == 200, response.text
        with with_principal(PrincipalContext(tenant_id=foreign_tenant, user_id='test', actor_type='staff')):
            with get_session_for_tenant(foreign_tenant) as db:
                assert db.scalar(text('SELECT count(*) FROM score_promotions')) == 0
                assert db.execute(text('DELETE FROM score_promotions WHERE session_id = :id'),
                                  {{'id': {own!r}}}).rowcount == 0
                db.rollback()
        response = client.post(base + 'reverse', params={{'dry_run': False}},
                               json={{'session_ids': [{own!r}]}}, headers=headers)
        assert response.status_code == 200, response.text
        assert client.post(base + 'promote', params={{'dry_run': False}}, json=own_body).status_code == 401
        assert client.post(base + 'promote', params={{'dry_run': False}},
                           json={{**own_body, 'tenant_id': foreign_tenant}}, headers=headers).status_code == 422
    """)
    env = {**os.environ, "AIW_DATABASE_URL": runtime_role_url, "AIW_DATABASE_OWNER_URL": runtime_role_url,
        "AIW_PLATFORM_OPERATOR_EMAILS": '["operator@cornell.edu"]',
        "AIW_PLATFORM_OPERATOR_PASSWORD": "operator-password-test", "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
        "AIW_JWT_SIGNING_KEYS": json.dumps({"v1": "tenancy-test-signing-key-00000000"}),
        "AIW_MODEL_PROVIDER": "smoke", "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
        "AIW_LITELLM_API_KEY": "sk-tenancy-test", "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests", os.environ.get("PYTHONPATH", "")))}
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _visible_runs(runtime_engine, foreign_tenant, foreign) == [("live", True)]
    assert _visible_runs(runtime_engine, own_tenant, own) == [("live", True), ("lab_import", False)]
    with runtime_engine.begin() as conn:
        enabled, forced = conn.execute(text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                                            "WHERE oid = 'score_promotions'::regclass")).one()
        assert enabled and forced


def test_census_is_counts_only_and_read_only_under_the_runtime_role(owner_engine, runtime_role_url):
    tenant = f"census_{uuid4().hex[:8]}"
    _, family = _served_session(owner_engine, tenant)
    sql = scoped_sql("score-switch-census-read.sql", tenant=tenant, family=family)
    url = make_url(runtime_role_url).set(drivername="postgresql").render_as_string(hide_password=False)
    received = []
    with psycopg.connect(url, autocommit=True) as connection:
        connection.add_notice_handler(lambda diagnostic: received.append(diagnostic.message_primary))
        connection.execute(sql, prepare=False)
        assert connection.execute("SELECT current_setting('app.current_tenant_id', true)").fetchone()[0] in (None, "")
    assert "score-switch-census: sessions 1" in received
    assert "score-switch-census: served moves_v1 1" in received
    assert "score-switch-census: stored recovery_day_v3 0" in received
    assert len(received) == 14
    assert all(line.rsplit(" ", 1)[-1].isdigit() and tenant not in line and family not in line for line in received)
