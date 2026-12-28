"""Single sign-on is off unless the deployment turns it on."""

from __future__ import annotations

import pytest

from app.core import secrets
from app.core.config import Settings, get_settings
from app.core.rate_limit import SSO_START_RATE_LIMIT
from app.repositories.store import store
from app.services import sso as sso_service
from app.services.sso import oidc
from test_phase_2b_2_sso import _set_sso_config

_REFUSAL = "single sign-on is not enabled for this deployment"


@pytest.fixture
def no_outbound_call(monkeypatch):
    for module, name in (
        (oidc, "fetch_openid_configuration"),
        (oidc, "exchange_code_for_tokens"),
        (secrets, "fetch_secret_string"),
    ):
        monkeypatch.setattr(module, name, lambda *_, **__: pytest.fail("unexpected outbound call"))


def test_the_setting_is_off_by_default(monkeypatch):
    monkeypatch.delenv("AIW_SSO_ENABLED", raising=False)
    assert Settings(_env_file=None).sso_enabled is False


def test_start_is_refused_for_a_configured_tenant(client, admin_headers, no_outbound_call):
    _set_sso_config(client, admin_headers)
    before = set(store.sso_state)

    response = client.get("/v1/auth/sso/tenant_a/start", follow_redirects=False)

    assert (response.status_code, response.json()["detail"]) == (403, _REFUSAL)
    assert "location" not in response.headers
    assert set(store.sso_state) == before


def test_callback_is_refused_for_a_login_that_started_while_on(
    client, admin_headers, monkeypatch, no_outbound_call,
):
    _set_sso_config(client, admin_headers)
    with monkeypatch.context() as enabled:
        enabled.setattr(get_settings(), "sso_enabled", True)
        state = sso_service.start_login(tenant_id="tenant_a")

    response = client.get(
        "/v1/auth/sso/tenant_a/callback", params={"code": "code", "state": state.jti},
    )

    assert (response.status_code, response.json()["detail"]) == (403, _REFUSAL)
    assert store.sso_state[state.jti]["consumed_at"] is None


def test_an_unknown_tenant_gets_the_same_refusal(client):
    response = client.get("/v1/auth/sso/no-such-tenant/start", follow_redirects=False)
    assert (response.status_code, response.json()["detail"]) == (403, _REFUSAL)


def test_every_refused_start_gets_the_same_answer(client):
    codes = {
        client.get("/v1/auth/sso/tenant_a/start", follow_redirects=False).status_code
        for _ in range(SSO_START_RATE_LIMIT + 5)
    }
    assert codes == {403}


def test_a_callback_without_parameters_is_refused(client):
    assert client.get("/v1/auth/sso/tenant_a/callback").status_code == 403
