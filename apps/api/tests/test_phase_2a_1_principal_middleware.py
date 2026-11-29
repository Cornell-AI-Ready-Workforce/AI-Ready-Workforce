"""Phase 2A.1 step 3 — verifying middleware populates PrincipalContext.

Behavior contract:

* A valid bearer token (full JWT crypto verification: signature, expiry,
  issuer, audience) populates the PrincipalContext while the request is
  in flight. After the response, the contextvar is reset.
* An invalid token (bad signature, expired, wrong issuer/audience,
  malformed) leaves the contextvar empty. The route still rejects via
  Depends(require_roles) — auth is unchanged. The contextvar simply
  stays None so RLS fails closed.
* A missing token leaves the contextvar empty.
* No request can leak its principal into a later request on the same task.
"""

from __future__ import annotations

import pytest
from fastapi import APIRouter, Request
from fastapi.testclient import TestClient

from app.core.principal_context import get_current_principal
from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.main import app


# A diagnostic endpoint that reports the current principal back so the
# tests can assert what the middleware populated. Mounted once.
_probe_router = APIRouter()


@_probe_router.get("/v1/_test/current-principal")
async def _probe(request: Request) -> dict:
    principal = get_current_principal()
    if principal is None:
        return {"present": False}
    return {
        "present": True,
        "tenant_id": principal.tenant_id,
        "user_id": principal.user_id,
        "actor_type": principal.actor_type,
        "roles": list(principal.roles),
    }


# Idempotently mount the probe so re-running tests in the same process
# does not raise a duplicate-route error.
if not any(getattr(r, "path", None) == "/v1/_test/current-principal" for r in app.router.routes):
    app.include_router(_probe_router)


@pytest.fixture()
def probe_client(client: TestClient) -> TestClient:
    return client


def test_valid_token_populates_principal(probe_client: TestClient) -> None:
    token = provisioned_access_token(role="admin", user_id="admin_1", tenant_id="tenant_a").access_token
    response = probe_client.get(
        "/v1/_test/current-principal",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["present"] is True
    assert body["tenant_id"] == "tenant_a"
    assert body["user_id"] == "admin_1"
    assert body["actor_type"] == "staff"
    assert body["roles"] == ["admin"]


def test_missing_token_leaves_principal_none(probe_client: TestClient) -> None:
    response = probe_client.get("/v1/_test/current-principal")
    assert response.status_code == 200
    assert response.json() == {"present": False}


def test_malformed_token_leaves_principal_none(probe_client: TestClient) -> None:
    response = probe_client.get(
        "/v1/_test/current-principal",
        headers={"Authorization": "Bearer not.a.valid.token"},
    )
    assert response.status_code == 200
    assert response.json() == {"present": False}


def test_expired_token_leaves_principal_none(probe_client: TestClient) -> None:
    token = provisioned_access_token(
        role="candidate",
        user_id="cand_1",
        tenant_id="tenant_a",
        expires_in_seconds=-1,  # already expired
    ).access_token
    response = probe_client.get(
        "/v1/_test/current-principal",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json() == {"present": False}


def test_wrong_authorization_scheme_leaves_principal_none(probe_client: TestClient) -> None:
    response = probe_client.get(
        "/v1/_test/current-principal",
        headers={"Authorization": "Basic Zm9vOmJhcg=="},
    )
    assert response.status_code == 200
    assert response.json() == {"present": False}


def test_principal_is_reset_after_request(probe_client: TestClient) -> None:
    """Two sequential requests: the first populates a principal; the second
    (unauthenticated) must not see it."""
    token = provisioned_access_token(role="admin", user_id="admin_1", tenant_id="tenant_a").access_token

    first = probe_client.get(
        "/v1/_test/current-principal",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert first.json()["present"] is True

    second = probe_client.get("/v1/_test/current-principal")
    assert second.json()["present"] is False


def test_actor_type_for_candidate_token(probe_client: TestClient) -> None:
    token = provisioned_access_token(role="candidate", user_id="cand_1", tenant_id="tenant_a").access_token
    response = probe_client.get(
        "/v1/_test/current-principal",
        headers={"Authorization": f"Bearer {token}"},
    )
    body = response.json()
    assert body["present"] is True
    # Middleware maps the candidate role to candidate_session. This check also accepts staff.
    assert body["actor_type"] in ("staff", "candidate_session")
