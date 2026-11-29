"""Removal cannot reach another tenant and takes write locks only on a real call."""

import json
import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import sessionmaker

from app.models.assessments import AssessmentParticipantModel
from app.models.entities import ReportModel, ScoreResultModel
from app.models.instruments import TaskFamilyModel
from app.models.sessions import SessionModel
from tests_tenancy_postgres.test_score_version_import_rls import _served_session, _visible_runs

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_remove_refuses_foreign_rows_and_keeps_forced_rls(runtime_role_url, owner_engine, runtime_engine):
    own_tenant, foreign_tenant = f"remove_a_{uuid4().hex[:8]}", f"remove_b_{uuid4().hex[:8]}"
    own, own_family = _served_session(owner_engine, own_tenant)
    foreign, foreign_family = _served_session(owner_engine, foreign_tenant)
    # This isolated route fixture uses UUID family ids, as required by score-version imports.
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
        from sqlalchemy import event, text
        from sqlalchemy.engine import Engine
        from app.main import app
        from app.db.session import SessionLocal
        from app.services.org_directory import ensure_organization
        from app.services.recovery_day_v3 import recovery_day_v3_pins
        from test_score_version_import import bundle, entry

        own_tenant, foreign_tenant = {own_tenant!r}, {foreign_tenant!r}
        ensure_organization(own_tenant)
        ensure_organization(foreign_tenant)
        client = TestClient(app)
        login = client.post('/v1/auth/operator-token', json={{'email': 'operator@cornell.edu',
                                                               'password': 'operator-password-test'}})
        assert login.status_code == 201, login.text
        headers = {{'Authorization': 'Bearer ' + login.json()['access_token']}}
        for tenant, sid, family in [(own_tenant, {own!r}, {own_family!r}),
                                   (foreign_tenant, {foreign!r}, {foreign_family!r})]:
            base = '/v1/operator/organizations/' + tenant + '/score-versions/'
            chunk = bundle([entry(sid)], [family])
            for label in ('recovery_day_v1', 'recovery_day_v3'):
                chunk['version_label'] = label
                if label == 'recovery_day_v3':
                    chunk['pins'].update(recovery_day_v3_pins())
                response = client.post(base + 'import', params={{'dry_run': False}}, json=chunk, headers=headers)
                assert response.status_code == 200, response.text
            response = client.post(base + 'promote', params={{'dry_run': False}},
                json={{'session_ids': [sid], 'version_label': 'recovery_day_v3', 'family_ids': [family]}}, headers=headers)
            assert response.status_code == 200, response.text
        route = '/v1/operator/organizations/' + own_tenant + '/score-versions/remove'
        statements = []
        event.listen(Engine, 'before_cursor_execute', lambda conn, cursor, sql, *rest: statements.append(sql))
        for ids in ([{foreign!r}], [{own!r}, {foreign!r}]):
            for dry_run in (True, False):
                body = {{'session_ids': ids}}
                if not dry_run:
                    body['payload_sha256'] = '0' * 64
                response = client.post(route, params={{'dry_run': dry_run}}, json=body, headers=headers)
                assert response.status_code == 409, response.text
                assert response.json()['error_code'] == 'score_switch_session_not_found', response.text
        statements.clear()
        response = client.post(route, params={{'dry_run': True}}, json={{'session_ids': [{own!r}]}}, headers=headers)
        assert response.status_code == 200 and response.json()['count'] == 2, response.text
        assert not any('FOR UPDATE' in sql for sql in statements)
        assert not any(sql.lstrip().upper().startswith(('INSERT ', 'UPDATE ', 'DELETE ')) for sql in statements)
        digest = response.json()['payload_sha256']
        statements.clear()
        response = client.post(route, params={{'dry_run': False}},
            json={{'session_ids': [{own!r}], 'payload_sha256': digest}}, headers=headers)
        assert response.status_code == 200 and response.json()['count'] == 2, response.text
        locks = [sql for sql in statements if 'FOR UPDATE' in sql and 'FROM sessions' in sql]
        assert len(locks) == 1 and 'ORDER BY sessions.id' in locks[0]
        assert client.post(route, params={{'dry_run': True}},
                           json={{'session_ids': [{own!r}], 'tenant_id': foreign_tenant}}, headers=headers).status_code == 422
        assert client.post(route, params={{'dry_run': True}}, json={{'session_ids': [{own!r}]}}).status_code == 401
        with SessionLocal() as db:
            for table in ('score_runs', 'score_results', 'score_promotions'):
                assert db.scalar(text('SELECT count(*) FROM ' + table)) == 0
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
    assert sorted(_visible_runs(runtime_engine, foreign_tenant, foreign)) == [
        ("lab_import", False), ("lab_import", True), ("live", False)]
    assert sorted(_visible_runs(runtime_engine, own_tenant, own)) == [("lab_import", True), ("live", False)]
    with runtime_engine.begin() as conn:
        for table in ("score_promotions", "score_runs", "score_results"):
            enabled, forced = conn.execute(text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                                                "WHERE oid = to_regclass(:table)"), {"table": table}).one()
            assert enabled and forced
        conn.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {"tenant": own_tenant})
        assert conn.execute(text("DELETE FROM score_results WHERE session_id = :id"), {"id": foreign}).rowcount == 0
