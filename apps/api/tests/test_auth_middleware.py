"""
Tests for the auth middleware that populates request.state.user.

The middleware performs soft authentication: it parses the Bearer token
and sets request.state.user when valid, but never blocks requests.
Per-route enforcement remains with get_user_context / require_roles.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.security import UserContext, issue_access_token
from app.main import app, auth_middleware


# ---------------------------------------------------------------------------
# Isolated probe app to inspect request.state.user set by the middleware.
#
# We attach the real auth middleware to a throwaway FastAPI rather than mounting
# a test-only route onto the production ``app`` — doing the latter at import time
# permanently pollutes the shared app for the whole pytest session and would
# expose an unauthenticated auth-state probe if test code were ever imported into
# a running app.
# ---------------------------------------------------------------------------

probe_app = FastAPI()
probe_app.add_middleware(BaseHTTPMiddleware, dispatch=auth_middleware)


@probe_app.get("/v1/_test/auth-state")
async def _auth_state_probe(request: Request) -> JSONResponse:
    """Diagnostic endpoint: returns the auth state set by the middleware."""
    user: UserContext | None = getattr(request.state, "user", None)
    if user is None:
        return JSONResponse({"authenticated": False})
    return JSONResponse(
        {
            "authenticated": True,
            "user_id": user.user_id,
            "role": user.role,
            "organization_id": user.organization_id,
        }
    )


@pytest.fixture()
def probe_client(client: TestClient) -> TestClient:
    """Client over the isolated probe app (real auth middleware + probe route).

    Depends on ``client`` only for its side effect — the DB schema it creates,
    which issue_access_token's org-slug lookup needs — but serves requests via
    the isolated probe app so the production app is never mutated.
    """
    with TestClient(probe_app) as probe:
        yield probe


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_auth_middleware_sets_user_for_valid_token(probe_client: TestClient, admin_headers) -> None:
    token = issue_access_token(
        role="admin",
        user_id="admin_1",
        organization_id="tenant_a",
    ).access_token

    response = probe_client.get(
        "/v1/_test/auth-state",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is True
    assert body["user_id"] == "admin_1"
    assert body["role"] == "admin"
    assert body["organization_id"] == "tenant_a"


def test_auth_middleware_sets_user_none_when_no_token(probe_client: TestClient) -> None:
    response = probe_client.get("/v1/_test/auth-state")
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is False


def test_auth_middleware_sets_user_none_for_invalid_token(probe_client: TestClient) -> None:
    response = probe_client.get(
        "/v1/_test/auth-state",
        headers={"Authorization": "Bearer not.a.valid.token"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is False


def test_auth_middleware_sets_user_none_for_expired_token(probe_client: TestClient) -> None:
    token = issue_access_token(
        role="candidate",
        user_id="candidate_1",
        organization_id="tenant_a",
        expires_in_seconds=-1,  # already expired
    ).access_token

    response = probe_client.get(
        "/v1/_test/auth-state",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is False


def test_auth_state_probe_is_not_mounted_on_production_app() -> None:
    """Importing this test module must not mutate the shared production app: the
    diagnostic probe lives only on the isolated ``probe_app``."""
    production_paths = {getattr(route, "path", None) for route in app.router.routes}
    assert "/v1/_test/auth-state" not in production_paths
    probe_paths = {getattr(route, "path", None) for route in probe_app.router.routes}
    assert "/v1/_test/auth-state" in probe_paths
