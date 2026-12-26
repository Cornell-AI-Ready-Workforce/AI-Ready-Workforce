"""Phase 2A.1c — public profile readable without a tenant principal.

The materialized ``tenant_public_profiles`` table is GLOBAL_SHARED so
unauthenticated / pre-launch candidate flows can render branding without
requiring an RLS principal. This test proves a fresh runtime-role session
with no principal set can read from it (which the operational
``tenant_configs`` would forbid).
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.principal_context import (
    PrincipalContext,
    set_current_principal,
    reset_current_principal,
    with_principal,
)
from app.db.session import register_principal_session_listener


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _factory(engine: Engine) -> sessionmaker:
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    register_principal_session_listener(factory)
    return factory


def _seed_public_profile(owner_engine: Engine, tenant_id: str, display_name: str) -> None:
    factory = _factory(owner_engine)
    with with_principal(
        PrincipalContext(tenant_id=tenant_id, user_id="seed", actor_type="staff", roles=())
    ):
        with factory() as db:
            db.execute(
                text(
                    """
                    INSERT INTO tenant_public_profiles (
                        tenant_id, display_name, branding, updated_at
                    ) VALUES (
                        :tenant_id, :display_name, '{}'::json, :now
                    )
                    ON CONFLICT (tenant_id) DO UPDATE
                        SET display_name = EXCLUDED.display_name,
                            updated_at = EXCLUDED.updated_at
                    """
                ),
                {
                    "tenant_id": tenant_id,
                    "display_name": display_name,
                    "now": datetime.now(timezone.utc),
                },
            )
            db.commit()


def test_public_profile_table_is_readable_without_principal(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    _seed_public_profile(owner_engine, "tenant_pub_a", "Tenant Alpha")
    _seed_public_profile(owner_engine, "tenant_pub_b", "Tenant Beta")

    factory = _factory(runtime_engine)

    # No principal set — RLS-protected operational tables would return zero
    # rows. The public-profile table is GLOBAL_SHARED so the read succeeds.
    token = set_current_principal(None)
    try:
        with factory() as db:
            rows = db.execute(
                text("SELECT tenant_id, display_name FROM tenant_public_profiles")
            ).all()
        names = {r[0]: r[1] for r in rows}
        assert names.get("tenant_pub_a") == "Tenant Alpha"
        assert names.get("tenant_pub_b") == "Tenant Beta"
    finally:
        reset_current_principal(token)


def test_tenant_configs_remains_protected_without_principal(
    owner_engine: Engine, runtime_engine: Engine
) -> None:
    """Belt-and-suspenders: tenant_configs is TENANT_OWNED + RLS-forced.

    Reading without a principal must return zero rows. This is the contrast
    that motivates the materialized public-profile table.
    """
    # Without a row of its own, this test passes on an empty table even when RLS is off.
    with owner_engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO tenant_configs (tenant_id, branding, ai_policy, review_policy, sso_config, integration_config, "
            "created_at, updated_at) VALUES ('tenant_pub_a', '{}'::json, '{}'::json, '{}'::json, '{}'::json, "
            "'{}'::json, now(), now()) ON CONFLICT (tenant_id) DO NOTHING"
        ))
    factory = _factory(runtime_engine)
    token = set_current_principal(None)
    try:
        with factory() as db:
            rows = db.execute(text("SELECT tenant_id FROM tenant_configs")).all()
        assert rows == []
    finally:
        reset_current_principal(token)

