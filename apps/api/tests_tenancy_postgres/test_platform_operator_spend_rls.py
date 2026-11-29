"""WS17 R8b operator spend reads stay behind operator auth and tenant RLS."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import register_principal_session_listener


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _factory(engine: Engine) -> sessionmaker:
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        future=True,
    )
    register_principal_session_listener(factory)
    return factory


def _seed_llm_call(
    owner_engine: Engine,
    *,
    tenant_id: str,
    cost_usd: Decimal,
) -> None:
    factory = _factory(owner_engine)
    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id="operator-spend-seed",
        actor_type="staff",
        roles=("admin",),
    )
    with with_principal(principal), factory() as db:
        db.execute(
            text(
                """
                INSERT INTO llm_call_records (
                    id, tenant_id, agent_type, provider, model_id_called,
                    model_id_served, purpose,
                    request_fingerprint, request_params, raw_response_body,
                    latency_ms, cost_usd, cost_source, priced_model_id,
                    created_at
                ) VALUES (
                    :id, :tenant_id, 'assistant', 'litellm', 'model',
                    'model', 'operator-spend-test',
                    :request_fingerprint, '{}'::json, '{}', 1, :cost_usd,
                    'provider_reported', 'model', :created_at
                )
                """
            ),
            {
                "id": str(uuid4()),
                "tenant_id": tenant_id,
                "request_fingerprint": uuid4().hex,
                "cost_usd": cost_usd,
                "created_at": datetime.now(timezone.utc),
            },
        )
        db.commit()


def test_operator_tenant_spend_read_cannot_see_other_tenant_rows(
    owner_engine: Engine,
    runtime_engine: Engine,
    monkeypatch,
) -> None:
    from app.services import platform_operator_spend

    _seed_llm_call(
        owner_engine,
        tenant_id="tenant_operator_spend_a",
        cost_usd=Decimal("1.25"),
    )
    _seed_llm_call(
        owner_engine,
        tenant_id="tenant_operator_spend_b",
        cost_usd=Decimal("9.75"),
    )
    runtime_factory = _factory(runtime_engine)
    monkeypatch.setattr(
        platform_operator_spend,
        "get_session_for_tenant",
        lambda _tenant_id: runtime_factory(),
    )
    principal = PrincipalContext(
        tenant_id="tenant_operator_spend_a",
        user_id="operator_1",
        actor_type="staff",
    )

    with with_principal(principal):
        today = datetime.now(timezone.utc).date()
        window = dict(from_date=today - timedelta(days=1), to_date=today)
        spend = platform_operator_spend.read_operator_tenant_spend(
            "tenant_operator_spend_a", **window
        )
        foreign_spend = platform_operator_spend.read_operator_tenant_spend(
            "tenant_operator_spend_b", **window
        )

    assert spend.total.spend_usd == Decimal("1.2500000000")
    assert spend.total.unpriced_calls == 0
    assert spend.total.calls == 1
    assert foreign_spend.total.calls == 0
    assert foreign_spend.total.spend_usd == 0


def test_tenant_principal_gets_explicit_denial_from_operator_spend(
    runtime_role_url: str,
) -> None:
    script = textwrap.dedent(
        """
        from fastapi.testclient import TestClient

        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        from app.main import app

        token = provisioned_access_token(
            role="admin",
            user_id="tenant-admin",
            tenant_id="tenant_operator_spend_denied",
            org_slug="tenant-operator-spend-denied",
        ).access_token
        response = TestClient(app).get(
            "/v1/operator/spend",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert response.status_code == 403, response.text
        assert response.json()["detail"] == "Forbidden", response.text
        assert response.json()["error_code"] == "forbidden", response.text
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
        "operator spend auth PostgreSQL subprocess failed\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
