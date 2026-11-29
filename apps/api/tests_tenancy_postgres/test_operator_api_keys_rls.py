"""Operator API keys stay behind forced RLS: operators only, digest lookup only, never deleted."""
import hashlib
import os
import subprocess
import sys
import textwrap
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.core.principal_context import PlatformOperatorContext, PrincipalContext, with_principal
from app.db.session import register_principal_session_listener
from scripts.provision_runtime_role import provision_runtime_role

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

OPERATOR = PlatformOperatorContext(subject="operator@cornell.edu")
TENANT_PRINCIPALS = {
    "no principal": None,
    "staff": PrincipalContext(tenant_id="tenant_a", user_id="admin_1", actor_type="staff", roles=("admin",)),
    "candidate": PrincipalContext(tenant_id="tenant_a", user_id="cand_1", actor_type="candidate_session", roles=("candidate",)),
    "other tenant": PrincipalContext(tenant_id="tenant_b", user_id="admin_2", actor_type="staff", roles=("admin",)),
    "delegated operator": PrincipalContext(tenant_id="tenant_a", user_id=OPERATOR.subject, actor_type="operator"),
}


def _digest(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


@pytest.fixture()
def keys(owner_engine):
    rows = [(str(uuid4()), _digest(f"key-{uuid4()}")) for _ in range(2)]
    with owner_engine.begin() as conn:
        conn.execute(text("DELETE FROM operator_api_keys"))
        for key_id, key_hash in rows:
            conn.execute(text(
                "INSERT INTO operator_api_keys (id, subject, label, key_hash, created_at) "
                "VALUES (:id, 'operator@cornell.edu', 'seed', :hash, now())"), {"id": key_id, "hash": key_hash})
    return rows


@pytest.fixture()
def runtime_sessions(runtime_engine):
    factory = sessionmaker(bind=runtime_engine)
    register_principal_session_listener(factory)
    return factory


def _insert(db, key_hash):
    db.execute(text("INSERT INTO operator_api_keys (id, subject, label, key_hash, created_at) "
                    "VALUES (:id, 'operator@cornell.edu', 'new', :hash, now())"), {"id": str(uuid4()), "hash": key_hash})


@pytest.mark.parametrize("name", TENANT_PRINCIPALS)
def test_non_operators_cannot_read_insert_or_update_keys(keys, runtime_sessions, name):
    with with_principal(TENANT_PRINCIPALS[name]), runtime_sessions() as db:
        assert db.execute(text("SELECT count(*) FROM operator_api_keys")).scalar_one() == 0
        assert db.execute(text("UPDATE operator_api_keys SET label = 'x'")).rowcount == 0
        with pytest.raises(DBAPIError, match="row-level security"):
            _insert(db, _digest("tenant insert"))


def test_platform_operator_reads_inserts_and_updates_but_cannot_delete(keys, runtime_sessions):
    with with_principal(OPERATOR), runtime_sessions() as db:
        assert db.execute(text("SELECT count(*) FROM operator_api_keys")).scalar_one() == 2
        _insert(db, _digest("operator insert"))
        assert db.execute(text("UPDATE operator_api_keys SET last_used_at = now()")).rowcount == 3
        db.commit()
    with with_principal(OPERATOR), runtime_sessions() as db:
        with pytest.raises(DBAPIError, match="permission denied"):
            db.execute(text("DELETE FROM operator_api_keys"))


def test_digest_setting_reads_one_row_and_resets_on_the_pooled_connection(keys, runtime_role_url):
    (first_id, first_hash), (second_id, _) = keys
    engine = create_engine(runtime_role_url, pool_size=1, max_overflow=0)
    try:
        with engine.begin() as conn:
            pid = conn.execute(text("SELECT pg_backend_pid()")).scalar_one()
            conn.execute(text("SELECT set_config('app.operator_api_key_digest', :digest, true)"), {"digest": first_hash})
            assert conn.execute(text("SELECT id FROM operator_api_keys")).scalars().all() == [first_id]
            assert conn.execute(text("SELECT count(*) FROM operator_api_keys WHERE id = :id"), {"id": second_id}).scalar_one() == 0
            assert conn.execute(text("UPDATE operator_api_keys SET label = 'x'")).rowcount == 0
        with engine.begin() as conn:
            assert conn.execute(text("SELECT pg_backend_pid()")).scalar_one() == pid
            assert conn.execute(text("SELECT count(*) FROM operator_api_keys")).scalar_one() == 0
            conn.execute(text("SELECT set_config('app.operator_api_key_digest', '', true)"))
            assert conn.execute(text("SELECT count(*) FROM operator_api_keys")).scalar_one() == 0
    finally:
        engine.dispose()


def test_key_principal_sees_no_tenant_rows(owner_engine, runtime_sessions):
    row_id = str(uuid4())
    with owner_engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO audit_logs (id, tenant_id, actor_role, action, resource_type, resource_id, metadata, "
            "prev_hash, entry_hash, created_at) VALUES (:id, 'tenant_a', 'admin', 'private', 'test', 'r1', "
            "'{}'::json, :prev, :hash, :now)"),
            # A unique prev_hash: the shared tenancy database may already hold tenant_a's GENESIS row.
            {"id": row_id, "prev": _digest(f"prev-{row_id}"), "hash": _digest(row_id), "now": datetime.now(timezone.utc)})
    key_operator = PlatformOperatorContext(subject=OPERATOR.subject, api_key_id=str(uuid4()))
    with with_principal(key_operator), runtime_sessions() as db:
        assert db.execute(text("SELECT count(*) FROM audit_logs WHERE id = :id"), {"id": row_id}).scalar_one() == 0


def test_provisioned_runtime_role_has_no_delete_on_keys(migrated_database_url):
    role = f"aiw_keys_role_{uuid4().hex[:8]}"
    provision_runtime_role(owner_url=migrated_database_url, role_name=role, password="provision-test")
    owner = create_engine(migrated_database_url)
    try:
        with owner.connect() as conn:
            granted = {privilege: conn.execute(text("SELECT has_table_privilege(:role, 'operator_api_keys', :p)"),
                                               {"role": role, "p": privilege}).scalar_one()
                       for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE")}
        assert granted == {"SELECT": True, "INSERT": True, "UPDATE": True, "DELETE": False}
    finally:
        with owner.begin() as conn:
            conn.execute(text(f'DROP OWNED BY "{role}"'))
            conn.execute(text(f'DROP ROLE "{role}"'))
        owner.dispose()


def test_key_lifecycle_over_http_under_the_runtime_role(migrated_database_url, runtime_role_url):
    script = textwrap.dedent('''
        import secrets
        from fastapi.testclient import TestClient
        from app.core.config import get_settings
        from app.main import app

        client = TestClient(app)
        settings = get_settings()
        settings.platform_operator_emails = ["operator@cornell.edu"]
        settings.platform_operator_password = "operator-password-test"
        login = client.post("/v1/auth/operator-token", json={
            "email": "operator@cornell.edu", "password": "operator-password-test"})
        assert login.status_code == 201, login.text
        password = {"Authorization": "Bearer " + login.json()["access_token"]}
        created = client.post("/v1/operator/api-keys", headers=password, json={"label": "runtime"})
        assert created.status_code == 201, created.text
        key = {"Authorization": "Bearer " + created.json()["key"]}
        session = client.get("/v1/operator/session", headers=key)
        assert session.status_code == 200, session.text
        listed = client.get("/v1/operator/api-keys", headers=password).json()["items"]
        assert [item["last_used_at"] is not None for item in listed if item["id"] == created.json()["id"]] == [True]
        assert client.get("/v1/cases", headers=key).status_code == 403
        assert client.post("/v1/operator/api-keys", headers=key, json={"label": "child"}).status_code == 403
        revoked = client.post("/v1/operator/api-keys/" + created.json()["id"] + "/revoke", headers=password)
        assert revoked.status_code == 200, revoked.text
        assert client.get("/v1/operator/session", headers=key).status_code == 401
        unknown = {"Authorization": "Bearer aiw_opk_" + secrets.token_urlsafe(32)}
        assert client.get("/v1/operator/session", headers=unknown).status_code == 401
    ''')
    env = {**os.environ,
           "AIW_DATABASE_URL": runtime_role_url,
           "AIW_DATABASE_OWNER_URL": migrated_database_url,
           "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
           "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
           "AIW_MODEL_PROVIDER": "smoke",
           "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
           "AIW_LITELLM_API_KEY": "sk-tenancy-test",
           "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
           "PYTHONPATH": os.pathsep.join(["apps/api", "apps/api/tests", os.environ.get("PYTHONPATH", "")])}
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
