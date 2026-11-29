from __future__ import annotations

from tests_tenancy_postgres.session_rows import insert_session

import os
import subprocess
import sys
import textwrap
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import register_principal_session_listener


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.fixture
def seeded_organizations(owner_engine):
    tenant_ids = []

    def seed(**kwargs):
        tenant_ids.append(kwargs["tenant_id"])
        _seed_organization(owner_engine, **kwargs)

    yield seed
    with owner_engine.begin() as connection:
        for table in (
            "event_logs", "assessment_participants", "assessment_runs", "sessions",
            "task_families", "case_specs", "tenant_configs", "organizations",
        ):
            key = "id" if table == "organizations" else "tenant_id"
            connection.execute(text(f"DELETE FROM {table} WHERE {key} = ANY(:ids)"), {"ids": tenant_ids})


def _factory(engine: Engine) -> sessionmaker:
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        future=True,
    )
    register_principal_session_listener(factory)
    return factory


def _seed_session(owner_engine: Engine, tenant_id: str) -> str:
    session_id = str(uuid4())
    case_id = str(uuid4())
    task_family_id = str(uuid4())
    now = datetime.now(timezone.utc)
    factory = _factory(owner_engine)
    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id="seed",
        actor_type="staff",
        roles=("admin",),
    )
    with with_principal(principal), factory() as db:
        db.execute(
            text(
                """
                INSERT INTO case_specs (
                    id, tenant_id, title, scenario, artifacts, metrics,
                    allowed_tools, simulator_block_ids, simulator_tool_ids,
                    status, version, assessment_format, datasets, parts,
                    blueprint_summary, blueprint_validation, created_at, updated_at
                ) VALUES (
                    :case_id, :tenant_id, 'Fan-out case', 'Scenario',
                    '[]'::json, '[]'::json, '[]'::json, '[]'::json, '[]'::json,
                    'published', 'v1', 'analysis_simulation', '[]'::json, '[]'::json,
                    '{}'::json, '{}'::json, :now, :now
                )
                """
            ),
            {"case_id": case_id, "tenant_id": tenant_id, "now": now},
        )
        db.execute(
            text(
                """
                INSERT INTO task_families (
                    id, tenant_id, case_id, variants, rubric_id, status,
                    template_lifecycle_status, version, generation_diagnostics,
                    scoring_config, validity_review, governance_policy
                ) VALUES (
                    :family_id, :tenant_id, :case_id, '[]'::json, 'rubric',
                    'published', 'active', 1, '{}'::json, '{}'::json,
                    '{}'::json, '{}'::json
                )
                """
            ),
            {
                "family_id": task_family_id,
                "tenant_id": tenant_id,
                "case_id": case_id,
            },
        )
        insert_session(db, session_id=session_id, tenant_id=tenant_id,
                       task_family_id=task_family_id, case_id=case_id, now=now, status="submitted", candidate_id="candidate")
        db.commit()
    return session_id


def _seed_organization(
    owner_engine: Engine,
    *,
    tenant_id: str,
    slug: str,
    isolation_tier: str = "shared",
) -> None:
    now = datetime.now(timezone.utc)
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO organizations (
                    id, slug, name, kind, created_at, updated_at
                ) VALUES (
                    :tenant_id, :slug, :name, 'customer', :now, :now
                )
                """
            ),
            {
                "tenant_id": tenant_id,
                "slug": slug,
                "name": tenant_id,
                "now": now,
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO tenant_configs (
                    tenant_id, config_version, schema_version, status,
                    isolation_tier, data_residency, branding, ai_policy,
                    review_policy, sso_config,
                    integration_config, updated_by_user_id, created_at,
                    updated_at, published_at
                ) VALUES (
                    :tenant_id, 1, 'v1', 'active', :isolation_tier, 'us',
                    '{}'::json, '{}'::json, '{}'::json, '{}'::json,
                    '{}'::json, NULL, :now, :now, NULL
                )
                """
            ),
            {"tenant_id": tenant_id, "now": now, "isolation_tier": isolation_tier},
        )


def _seed_participant(owner_engine, tenant_id, session_id):
    from app.models.assessments import AssessmentParticipantModel, AssessmentRunModel
    from app.models.events import EventLogModel
    from app.models.sessions import SessionModel

    now = datetime.now(timezone.utc)
    with _factory(owner_engine).begin() as db:
        session = db.get(SessionModel, session_id)
        run_id, participant_id = str(uuid4()), str(uuid4())
        db.add(AssessmentRunModel(id=run_id, organization_id=tenant_id, task_family_id=session.task_family_id,
            title="Study", status="active", attempt_keys=["baseline"]))
        db.flush()
        db.add(AssessmentParticipantModel(id=participant_id, organization_id=tenant_id, run_id=run_id,
            task_family_id=session.task_family_id, session_id=session_id, participant_label="Private participant",
            participant_email="private@example.invalid", launch_token_hash=uuid4().hex * 2, submitted_at=now))
        db.add(EventLogModel(id=str(uuid4()), tenant_id=tenant_id, session_id=session_id, event_type="session_started",
            payload={}, created_at=now, occurred_at=now, schema_version="0.3.0", stream_position=1, actor="system",
            producer="session_lifecycle", trust_class="server_authoritative", producer_event_id=str(uuid4())))
    return participant_id


def test_organization_bootstrap_provisions_config_under_runtime_rls(
    owner_engine: Engine,
    runtime_engine: Engine,
    monkeypatch,
) -> None:
    from app.repositories.sql_store import SQLStore
    from app.services import org_directory

    runtime_factory = _factory(runtime_engine)
    runtime_store = SQLStore(
        session_factory=runtime_factory,
        tenant_session_factory=runtime_factory,
    )
    monkeypatch.setattr(org_directory, "SessionLocal", runtime_factory)
    monkeypatch.setattr(org_directory, "store", runtime_store)

    suffix = uuid4().hex[:8]
    tenant_id = f"tenant_bootstrap_{suffix}"
    organization = org_directory.ensure_organization(
        tenant_id,
        slug=f"bootstrap-{suffix}",
        name="Bootstrap Tenant",
    )

    assert organization.organization_id == tenant_id
    assert runtime_store.tenant_configs.get(tenant_id) is None
    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id="bootstrap-verifier",
        actor_type="staff",
        roles=("admin",),
    )
    with with_principal(principal):
        config = runtime_store.tenant_configs.get(tenant_id)
    assert config is not None
    assert config["config_version"] == 1
    assert config["status"] == "active"
    assert config["isolation_tier"] == "shared"
    assert config["data_residency"] == "us"

    blocked_tenant_id = f"tenant_blocked_{suffix}"
    with with_principal(principal), pytest.raises(
        org_directory.OrganizationProvisioningError,
        match=f"organization_provisioning_principal_mismatch:{blocked_tenant_id}",
    ):
        org_directory.ensure_organization(
            blocked_tenant_id,
            slug=f"blocked-{suffix}",
            name="Blocked Tenant",
        )
    with owner_engine.connect() as connection:
        assert connection.execute(
            text("SELECT count(*) FROM organizations WHERE id = :tenant_id"),
            {"tenant_id": blocked_tenant_id},
        ).scalar_one() == 0
        assert connection.execute(
            text("SELECT count(*) FROM tenant_configs WHERE tenant_id = :tenant_id"),
            {"tenant_id": blocked_tenant_id},
        ).scalar_one() == 0


def test_operator_delegated_usage_read_cannot_see_other_tenant_rows(
    owner_engine: Engine,
    runtime_engine: Engine,
    monkeypatch,
) -> None:
    from app.services import platform_operator_reads

    session_a = _seed_session(owner_engine, "tenant_operator_a")
    session_b = _seed_session(owner_engine, "tenant_operator_b")
    runtime_factory = _factory(runtime_engine)
    monkeypatch.setattr(
        platform_operator_reads,
        "get_session_for_tenant",
        lambda _tenant_id: runtime_factory(),
    )

    principal = PrincipalContext(
        tenant_id="tenant_operator_a",
        user_id="operator_1",
        actor_type="staff",
    )
    with with_principal(principal):
        usage = platform_operator_reads.read_operator_tenant_usage(
            "tenant_operator_a"
        )
        with runtime_factory() as db:
            visible_ids = set(db.execute(text("SELECT id FROM sessions")).scalars())

    assert usage.sessions == 1
    assert session_a in visible_ids
    assert session_b not in visible_ids


def test_operator_organizations_endpoint_routes_each_tenant_through_runtime_rls(
    owner_engine: Engine,
    runtime_role_url: str,
) -> None:
    suffix = uuid4().hex[:8]
    tenant_a = f"tenant_operator_http_a_{suffix}"
    tenant_b = f"tenant_operator_http_b_{suffix}"
    _seed_organization(
        owner_engine,
        tenant_id=tenant_a,
        slug=f"000-operator-a-{suffix}",
    )
    _seed_organization(
        owner_engine,
        tenant_id=tenant_b,
        slug=f"000-operator-b-{suffix}",
    )
    _seed_session(owner_engine, tenant_a)
    _seed_session(owner_engine, tenant_b)
    _seed_session(owner_engine, tenant_b)

    script = textwrap.dedent(
        f"""
        from fastapi.testclient import TestClient
        from sqlalchemy import event, text

        from app.core.principal_context import PrincipalContext, get_current_principal
        from app.db.session import engine
        from app.main import app

        with engine.connect() as connection:
            role = connection.execute(
                text(
                    "SELECT session_user, rolsuper, rolbypassrls "
                    "FROM pg_roles WHERE rolname = session_user"
                )
            ).one()
        assert tuple(role) == ("aiw_app_test", False, False), tuple(role)

        delegated_usage_tenants = []

        def capture_usage_principal(
            _connection,
            _cursor,
            statement,
            _parameters,
            _context,
            _executemany,
        ):
            if "FROM sessions" not in statement or "count(" not in statement:
                return
            principal = get_current_principal()
            delegated_usage_tenants.append(
                principal.tenant_id
                if isinstance(principal, PrincipalContext)
                else None
            )

        event.listen(engine, "before_cursor_execute", capture_usage_principal)
        try:
            with TestClient(app) as client:
                minted = client.post(
                    "/v1/auth/operator-token",
                    json={{
                        "email": "operator@cornell.edu",
                        "password": "operator-password-test",
                    }},
                )
                assert minted.status_code == 201, minted.text
                response = client.get(
                    "/v1/operator/organizations?limit=2",
                    headers={{
                        "Authorization": f"Bearer {{minted.json()['access_token']}}",
                        "X-Request-Id": "operator-http-rls-{suffix}",
                    }},
                )
        finally:
            event.remove(engine, "before_cursor_execute", capture_usage_principal)

        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert [item["organization_id"] for item in items] == [
            {tenant_a!r},
            {tenant_b!r},
        ]
        assert items[0]["status"] == "available", items[0]
        assert items[0]["usage"]["sessions"] == 1, items[0]
        assert items[1]["usage"]["sessions"] == 2, items[1]
        assert delegated_usage_tenants == [{tenant_a!r}, {tenant_b!r}], (
            delegated_usage_tenants
        )
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
            "AIW_JWT_SIGNING_KEYS": (
                '{"v1":"tenancy-test-signing-key-00000000"}'
            ),
            "AIW_PLATFORM_OPERATOR_EMAILS": '["operator@cornell.edu"]',
            "AIW_PLATFORM_OPERATOR_PASSWORD": "operator-password-test",
            "AIW_MODEL_PROVIDER": "smoke",
            "PYTHONPATH": os.pathsep.join(
                part
                for part in (
                    "apps/api",
                    env.get("PYTHONPATH", ""),
                )
                if part
            ),
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=os.getcwd(),
        env=env,
        check=False,
    )

    assert result.returncode == 0, (
        "operator organizations HTTP PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )


@pytest.mark.parametrize("isolation_tier", ["shared", "dedicated"])
def test_operator_drilldown_routes_target_tenant_reads_through_runtime_rls(
    owner_engine: Engine,
    runtime_role_url: str,
    isolation_tier: str,
    seeded_organizations,
) -> None:
    suffix = uuid4().hex[:8]
    tenant_a = f"tenant_operator_detail_a_{suffix}"
    tenant_b = f"tenant_operator_detail_b_{suffix}"
    seeded_organizations(
        tenant_id=tenant_a,
        slug=f"000-operator-detail-a-{suffix}",
        isolation_tier=isolation_tier,
    )
    seeded_organizations(
        tenant_id=tenant_b,
        slug=f"000-operator-detail-b-{suffix}",
    )
    session_a = _seed_session(owner_engine, tenant_a)
    session_b = _seed_session(owner_engine, tenant_b)
    _seed_participant(owner_engine, tenant_a, session_a)
    _seed_participant(owner_engine, tenant_b, session_b)

    script = textwrap.dedent(
        f"""
        from fastapi.testclient import TestClient
        from sqlalchemy import event

        from app.core.principal_context import PrincipalContext, get_current_principal
        from app.db.session import engine
        from app.main import app

        delegated_session_tenants = []

        def capture_session_principal(
            _connection,
            _cursor,
            statement,
            _parameters,
            _context,
            _executemany,
        ):
            if "FROM sessions" not in statement:
                return
            principal = get_current_principal()
            delegated_session_tenants.append(
                principal.tenant_id
                if isinstance(principal, PrincipalContext)
                else None
            )

        event.listen(engine, "before_cursor_execute", capture_session_principal)
        try:
            with TestClient(app) as client:
                minted = client.post(
                    "/v1/auth/operator-token",
                    json={{
                        "email": "operator@cornell.edu",
                        "password": "operator-password-test",
                    }},
                )
                assert minted.status_code == 201, minted.text
                headers = {{
                    "Authorization": f"Bearer {{minted.json()['access_token']}}"
                }}
                detail = client.get(
                    "/v1/operator/organizations/{tenant_a}",
                    headers=headers,
                )
                activity = client.get(
                    "/v1/operator/organizations/{tenant_a}/activity",
                    headers=headers,
                )
        finally:
            event.remove(engine, "before_cursor_execute", capture_session_principal)

        assert detail.status_code == 200, detail.text
        assert detail.json()["status"] == "available", detail.text
        assert detail.json()["usage"]["sessions"] == 1, detail.text
        assert detail.json()["entered_count"] == detail.json()["completed_count"] == 1, detail.text
        assert activity.status_code == 200, activity.text
        assert activity.json()["status"] == "available", activity.text
        assert activity.json()["activity"]["active_cases"] == 1, activity.text
        recent_ids = {{item["id"] for item in activity.json()["activity"]["recent_sessions"]}}
        assert recent_ids == {{{session_a!r}}}, activity.text
        assert {session_b!r} not in activity.text
        assert set(delegated_session_tenants) == {{{tenant_a!r}}}, delegated_session_tenants
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DEPLOY_TIER": isolation_tier,
            "AIW_DEDICATED_TENANT_SLUG": f"000-operator-detail-a-{suffix}",
            "AIW_DEDICATED_TENANT_ID": tenant_a,
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
            "AIW_JWT_SIGNING_KEYS": (
                '{"v1":"tenancy-test-signing-key-00000000"}'
            ),
            "AIW_PLATFORM_OPERATOR_EMAILS": '["operator@cornell.edu"]',
            "AIW_PLATFORM_OPERATOR_PASSWORD": "operator-password-test",
            "AIW_MODEL_PROVIDER": "smoke",
            "PYTHONPATH": os.pathsep.join(
                part
                for part in ("apps/api", env.get("PYTHONPATH", ""))
                if part
            ),
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=os.getcwd(),
        env=env,
        check=False,
    )

    assert result.returncode == 0, (
        "operator drill-down PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )


@pytest.mark.parametrize("isolation_tier", ["shared", "dedicated"])
def test_operator_candidate_export_routes_each_tenant_through_runtime_rls(
    owner_engine: Engine,
    runtime_role_url: str,
    seeded_organizations,
    isolation_tier,
) -> None:
    suffix = uuid4().hex[:8]
    tenant_a = f"tenant_operator_export_a_{suffix}"
    tenant_b = f"tenant_operator_export_b_{suffix}"
    seeded_organizations(
        tenant_id=tenant_a,
        slug=f"000-operator-export-a-{suffix}",
        isolation_tier=isolation_tier,
    )
    seeded_organizations(
        tenant_id=tenant_b,
        slug=f"000-operator-export-b-{suffix}",
    )
    session_a = _seed_session(owner_engine, tenant_a)
    session_b = _seed_session(owner_engine, tenant_b)
    participant_a = _seed_participant(owner_engine, tenant_a, session_a)
    participant_b = _seed_participant(owner_engine, tenant_b, session_b)

    script = textwrap.dedent(
        f"""
        import io
        import json
        from zipfile import ZipFile

        from fastapi.testclient import TestClient
        from sqlalchemy import event

        from app.core.principal_context import PrincipalContext, get_current_principal
        from app.db.session import engine
        from app.main import app

        delegated_session_tenants = []

        def capture_session_principal(
            _connection,
            _cursor,
            statement,
            _parameters,
            _context,
            _executemany,
        ):
            if "FROM sessions" not in statement:
                return
            principal = get_current_principal()
            delegated_session_tenants.append(
                principal.tenant_id
                if isinstance(principal, PrincipalContext)
                else None
            )

        event.listen(engine, "before_cursor_execute", capture_session_principal)
        try:
            with TestClient(app) as client:
                minted = client.post(
                    "/v1/auth/operator-token",
                    json={{
                        "email": "operator@cornell.edu",
                        "password": "operator-password-test",
                    }},
                )
                assert minted.status_code == 201, minted.text
                response = client.get(
                    "/v1/operator/candidate-data.zip",
                    headers={{
                        "Authorization": f"Bearer {{minted.json()['access_token']}}"
                    }},
                )
        finally:
            event.remove(engine, "before_cursor_execute", capture_session_principal)

        assert response.status_code == 200, response.text
        with ZipFile(io.BytesIO(response.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            paths = {{
                item["organization_id"]: item["archive_path"]
                for item in manifest["organizations"]
            }}

            def session_ids(tenant_id):
                body = archive.read(
                    f"{{paths[tenant_id]}}/tables/sessions.jsonl"
                ).decode()
                return {{json.loads(line)["id"] for line in body.splitlines()}}

            assert session_ids({tenant_a!r}) == {{{session_a!r}}}
            assert session_ids({tenant_b!r}) == {{{session_b!r}}}
            assert {session_b!r} not in session_ids({tenant_a!r})
            assert {session_a!r} not in session_ids({tenant_b!r})
            for tenant_id, participant_id in (({tenant_a!r}, {participant_a!r}), ({tenant_b!r}, {participant_b!r})):
                rows = [json.loads(line) for line in archive.read(
                    f"{{paths[tenant_id]}}/tables/assessment_participants.jsonl"
                ).decode().splitlines()]
                assert {{row["id"] for row in rows}} == {{participant_id}}, rows
                assert all(row["tenant_id"] == tenant_id for row in rows), rows

        assert {tenant_a!r} in delegated_session_tenants
        assert {tenant_b!r} in delegated_session_tenants
        assert None not in delegated_session_tenants, delegated_session_tenants

        # A second dedicated org is unreachable even when the local pilot was read successfully.
        from sqlalchemy import text
        from app.core.principal_context import with_principal
        from app.db.session import SessionLocal
        with with_principal(PrincipalContext(tenant_id={tenant_b!r}, user_id="seed", actor_type="staff")), SessionLocal.begin() as db:
            db.execute(text("UPDATE tenant_configs SET isolation_tier = 'dedicated' WHERE tenant_id = :tenant"),
                {{"tenant": {tenant_b!r}}})
        with TestClient(app) as client:
            denied = client.get("/v1/operator/candidate-data.zip",
                headers={{"Authorization": f"Bearer {{minted.json()['access_token']}}"}})
        assert denied.status_code == 503, denied.text
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DEPLOY_TIER": isolation_tier,
            "AIW_DEDICATED_TENANT_SLUG": f"000-operator-export-a-{suffix}",
            "AIW_DEDICATED_TENANT_ID": tenant_a,
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
            "AIW_JWT_SIGNING_KEYS": (
                '{"v1":"tenancy-test-signing-key-00000000"}'
            ),
            "AIW_PLATFORM_OPERATOR_EMAILS": '["operator@cornell.edu"]',
            "AIW_PLATFORM_OPERATOR_PASSWORD": "operator-password-test",
            "AIW_MODEL_PROVIDER": "smoke",
            "PYTHONPATH": os.pathsep.join(
                part
                for part in ("apps/api", env.get("PYTHONPATH", ""))
                if part
            ),
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=os.getcwd(),
        env=env,
        check=False,
    )

    assert result.returncode == 0, (
        "operator candidate export PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )


def test_operator_drilldown_auth_and_mutation_boundaries(
    runtime_role_url: str,
) -> None:
    script = textwrap.dedent(
        """
        from datetime import datetime, timedelta, timezone

        import jwt
        from fastapi.testclient import TestClient

        from app.core.config import get_settings
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.main import app

        paths = (
            "/v1/operator/organizations/tenant_target",
            "/v1/operator/organizations/tenant_target/activity",
            "/v1/operator/organizations/tenant_target/assessment-runs",
            "/v1/operator/organizations/tenant_target/assessment-runs/"
            "00000000-0000-0000-0000-000000000001/research-export/jobs/00000000-0000-0000-0000-000000000002",
            "/v1/operator/candidate-data.zip",
        )
        with TestClient(app) as client:
            for role in ("admin", "hiring_specialist"):
                tenant_token = provisioned_access_token(
                    role=role,
                    user_id=f"tenant-{role}",
                    tenant_id="tenant_target",
                    org_slug="tenant-target",
                ).access_token
                for path in paths:
                    denied = client.get(
                        path,
                        headers={"Authorization": f"Bearer {tenant_token}"},
                    )
                    assert denied.status_code == 403, denied.text

            settings = get_settings()
            now = datetime.now(timezone.utc)
            tainted_operator_token = jwt.encode(
                {
                    "sub": "operator_1",
                    "role": "platform_operator",
                    "actor_type": "platform_operator",
                    "tenant_id": "tenant_target",
                    "iat": int(now.timestamp()),
                    "exp": int((now + timedelta(hours=1)).timestamp()),
                    "iss": settings.jwt_issuer,
                    "aud": settings.jwt_audience,
                },
                settings.jwt_signing_keys[settings.jwt_active_kid],
                algorithm="HS256",
                headers={"kid": settings.jwt_active_kid},
            )
            for path in paths:
                rejected = client.get(
                    path,
                    headers={
                        "Authorization": f"Bearer {tainted_operator_token}"
                    },
                )
                assert rejected.status_code == 401, rejected.text

            minted = client.post(
                "/v1/auth/operator-token",
                json={
                    "email": "operator@cornell.edu",
                    "password": "operator-password-test",
                },
            )
            assert minted.status_code == 201, minted.text
            operator_headers = {
                "Authorization": f"Bearer {minted.json()['access_token']}"
            }
            for path in paths:
                for method in ("POST", "PUT", "PATCH", "DELETE"):
                    forbidden = client.request(
                        method,
                        path,
                        headers=operator_headers,
                        json={"status": "mutated"},
                    )
                    # PATCH on the organization path is the operator edit
                    # route; an invalid status value is refused with 422.
                    if method == "PATCH" and path == "/v1/operator/organizations/tenant_target":
                        assert forbidden.status_code == 422, forbidden.text
                    else:
                        assert forbidden.status_code == 405, forbidden.text
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "AIW_DATABASE_URL": runtime_role_url,
            "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
            "AIW_JWT_SIGNING_KEYS": (
                '{"v1":"tenancy-test-signing-key-00000000"}'
            ),
            "AIW_PLATFORM_OPERATOR_EMAILS": '["operator@cornell.edu"]',
            "AIW_PLATFORM_OPERATOR_PASSWORD": "operator-password-test",
            "AIW_MODEL_PROVIDER": "smoke",
            "PYTHONPATH": os.pathsep.join(
                part
                for part in ("apps/api", env.get("PYTHONPATH", ""))
                if part
            ),
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=os.getcwd(),
        env=env,
        check=False,
    )

    assert result.returncode == 0, (
        "operator drill-down auth PostgreSQL subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
