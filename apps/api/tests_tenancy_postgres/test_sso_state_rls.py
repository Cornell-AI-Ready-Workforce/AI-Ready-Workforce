"""SSO start/callback state under the runtime role.

The SSO routes run before authentication, so ``_set_sso_tenant_scope`` sets
``app.current_tenant_id`` from the URL tenant outside PrincipalContext. A state
row issued for tenant A must not be consumable through tenant B's callback.
"""

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_sso_state_is_scoped_to_url_tenant_under_runtime_role(migrated_database_url, runtime_role_url):
    script = textwrap.dedent('''
        import os
        from datetime import datetime, timedelta, timezone
        from sqlalchemy import select, text
        from app.db.session import SessionLocal
        from app.models.identity import SSOStateModel
        from app.services.org_directory import ensure_organization
        from app.services.sso import oidc

        suffix = os.environ["SSO_SUFFIX"]
        a, b = "sso_a_" + suffix, "sso_b_" + suffix
        ensure_organization(a)
        ensure_organization(b)
        jti = "jti_" + suffix
        oidc._persist_state(jti=jti, tenant_id=a, code_verifier="v", nonce="n",
                            redirect_after_path="/dashboard",
                            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5))

        # No principal and no URL scope: the row is invisible.
        with SessionLocal() as db:
            assert db.scalars(select(SSOStateModel).where(SSOStateModel.jti == jti)).all() == []
            assert db.execute(text("SELECT current_setting('app.current_tenant_id', true)")).scalar() in (None, "")

        try:
            oidc._consume_state(jti, b)
        except oidc.SSOError as exc:
            assert "unknown SSO state" in str(exc), exc
        else:
            raise AssertionError("tenant B consumed tenant A's SSO state")

        row = oidc._consume_state(jti, a)
        assert row["tenant_id"] == a and row["consumed_at"] is not None
    ''')
    env = {**os.environ,
           "SSO_SUFFIX": uuid4().hex[:8],
           "AIW_DATABASE_URL": runtime_role_url,
           "AIW_DATABASE_OWNER_URL": migrated_database_url,
           "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
           "AIW_MODEL_PROVIDER": "smoke",
           "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
           "AIW_LITELLM_API_KEY": "sk-tenancy-test",
           "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
           "PYTHONPATH": os.pathsep.join(["apps/api", "apps/api/tests", os.environ.get("PYTHONPATH", "")])}
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr[-3000:]
