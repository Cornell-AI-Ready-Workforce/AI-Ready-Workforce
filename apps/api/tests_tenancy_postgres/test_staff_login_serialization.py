import os
import subprocess
import sys
import textwrap

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_dev_login_holds_organization_lock_through_token_mint(runtime_role_url):
    script = textwrap.dedent('''
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from time import monotonic, sleep
        from unittest.mock import patch
        from uuid import uuid4

        import jwt
        from fastapi.testclient import TestClient
        from sqlalchemy import text

        from app.core.principal_context import PlatformOperatorContext
        from app.db.session import SessionLocal
        from app.main import app
        from app.schemas.org_portal import OrgUpdateRequest
        from app.services.org_directory import ensure_membership, ensure_organization, ensure_user
        from app.services.org_portal import update_organization
        from app.core.staff_identity import resolve_staff_claims

        slug = "serial-" + uuid4().hex[:12]
        tenant = "org_" + slug
        ensure_organization(tenant, slug=slug)
        ensure_user(slug, email=slug + "@example.test")
        ensure_membership(organization_id=tenant, user_id=slug, role="admin")
        client = TestClient(app)
        minting, release = Event(), Event()
        original_encode = jwt.encode

        def paused_encode(*args, **kwargs):
            minting.set()
            assert release.wait(10), "token mint was not released"
            return original_encode(*args, **kwargs)

        with patch("app.core.security.jwt.encode", paused_encode), ThreadPoolExecutor(max_workers=2) as pool:
            login = pool.submit(client.post, "/v1/dev/login-as",
                headers={"X-Bootstrap-Token": "aiw-bootstrap-tenancy-test"},
                json={"org_slug": slug, "user_id": slug})
            try:
                assert minting.wait(10), "login never reached token mint"
                suspension = pool.submit(update_organization,
                    PlatformOperatorContext(subject="operator@cornell.edu"), tenant,
                    OrgUpdateRequest(status="suspended"))
                blocked = False
                deadline = monotonic() + 5
                while monotonic() < deadline and not suspension.done():
                    with SessionLocal() as db:
                        blocked = db.scalar(text("""
                            SELECT EXISTS (
                                SELECT 1 FROM pg_stat_activity
                                WHERE datname = current_database()
                                  AND wait_event_type = 'Lock'
                                  AND query LIKE '%organizations%'
                                  AND cardinality(pg_blocking_pids(pid)) > 0
                            )
                        """))
                    if blocked:
                        break
                    sleep(0.01)
                assert blocked, "suspension did not wait for token mint"
            finally:
                release.set()
            response = login.result(timeout=10)
            assert response.status_code == 200, response.text
            assert suspension.result(timeout=10).status == "suspended"

        claims = jwt.decode(response.json()["access_token"], options={"verify_signature": False})
        assert resolve_staff_claims(claims) is None
    ''')
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_AUTH_BOOTSTRAP_TOKEN": "aiw-bootstrap-tenancy-test",
        "AIW_DEV_PORTAL_ENABLED": "true",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_MODEL_PROVIDER": "smoke",
        "PYTHONPATH": "apps/api",
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_disable_and_suspension_serialize_without_deadlock(runtime_role_url):
    script = textwrap.dedent('''
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from time import monotonic, sleep
        from unittest.mock import patch
        from uuid import uuid4

        from sqlalchemy import text

        from app.core.principal_context import PlatformOperatorContext
        from app.db.session import SessionLocal
        from app.models.identity import MembershipModel, UserModel
        from app.models.organizations import OrganizationModel
        from app.schemas.org_portal import OrgUpdateRequest
        from app.services import org_portal
        from app.services.org_directory import ensure_organization

        suffix = uuid4().hex[:12]
        tenant = "org_disable_serial_" + suffix
        staff_id, admin_id = "aaaa-" + suffix, "zzzz-" + suffix
        ensure_organization(tenant)
        with SessionLocal.begin() as db:
            # Insert the target first so the bulk UPDATE reaches it before the admin.
            for member_id, role in ((staff_id, "org_staff"), (admin_id, "org_admin")):
                db.add(UserModel(id=member_id, email=member_id + "@example.test", display_name=role))
                db.add(MembershipModel(id=member_id, user_id=member_id, organization_id=tenant, role=role))
                db.flush()

        operator = PlatformOperatorContext(subject="operator@cornell.edu")
        admins_locked, release = Event(), Event()
        original_member_in_org = org_portal.member_in_org

        def paused_target_lookup(*args, **kwargs):
            admins_locked.set()
            assert release.wait(10), "disable was not released"
            return original_member_in_org(*args, **kwargs)

        def disable():
            with org_portal.operator_target(operator, tenant):
                return org_portal.disable_staff(tenant, staff_id, operator)

        with patch.object(org_portal, "member_in_org", paused_target_lookup), ThreadPoolExecutor(max_workers=2) as pool:
            disabling = pool.submit(disable)
            try:
                assert admins_locked.wait(10), "disable never locked the admin"
                suspending = pool.submit(org_portal.update_organization, operator, tenant,
                    OrgUpdateRequest(status="suspended"))
                blocked = False
                deadline = monotonic() + 5
                while monotonic() < deadline and not suspending.done():
                    with SessionLocal() as db:
                        blocked = db.scalar(text("""
                            SELECT EXISTS (
                                SELECT 1 FROM pg_stat_activity
                                WHERE datname = current_database()
                                  AND wait_event_type = 'Lock'
                                  AND cardinality(pg_blocking_pids(pid)) > 0
                            )
                        """))
                    if blocked:
                        break
                    sleep(0.01)
                assert blocked, "suspension never overlapped the disable transaction"
            finally:
                release.set()
            assert disabling.result(timeout=10).status == "disabled"
            assert suspending.result(timeout=10).status == "suspended"

        with SessionLocal() as db:
            assert db.get(MembershipModel, staff_id).is_active is False
            assert db.get(OrganizationModel, tenant).status == "suspended"
    ''')
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_MODEL_PROVIDER": "smoke",
        "PYTHONPATH": "apps/api",
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
