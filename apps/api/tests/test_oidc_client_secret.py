import sys
from unittest.mock import MagicMock, Mock
from urllib.parse import parse_qs

import jwt
import pytest

from app.core import secrets
from app.core.config import get_settings
from app.services.sso import oidc

_REF = "aiw/sso/tenant_a/oidc"
_VALUE = " synthetic+client&secret-for-testing "
_EXCHANGE = oidc.exchange_code_for_tokens


@pytest.fixture
def config(monkeypatch):
    config = {
        "issuer": "https://idp.example.test",
        "token_endpoint": "https://idp.example.test/token",
        "redirect_uri": "https://app.example.test/callback",
        "client_id": "client",
        "client_secret_ref": _REF,
        "client_secret": "synthetic-literal-client-secret-for-testing",
    }
    monkeypatch.setattr(oidc, "_resolved_sso_config_for", lambda tenant_id: config)
    monkeypatch.setattr(get_settings(), "managed_secrets_enabled", True)
    monkeypatch.setattr(get_settings(), "sso_enabled", True)
    monkeypatch.setattr(secrets, "fetch_secret_string", lambda _: pytest.fail("unexpected fetch"))
    monkeypatch.setattr(oidc, "_consume_state", Mock(return_value={"code_verifier": "pkce", "nonce": "expected"}))
    monkeypatch.setattr(oidc, "exchange_code_for_tokens", lambda **_: pytest.fail("unexpected token request"))
    return config


def _callback():
    oidc.complete_login(jti="state", code="code", tenant_id="tenant_a")


def test_token_request_uses_resolved_secret(config, monkeypatch):
    fetch = Mock(return_value=_VALUE)
    monkeypatch.setattr(secrets, "fetch_secret_string", fetch)
    monkeypatch.setattr(oidc, "exchange_code_for_tokens", _EXCHANGE)
    urlopen = MagicMock()
    response = urlopen.return_value.__enter__.return_value
    response.status = 200
    response.read.return_value = b"{}"
    monkeypatch.setattr(oidc.urllib.request, "urlopen", urlopen)

    with pytest.raises(oidc.SSOError, match="did not return an id_token"):
        _callback()

    request = urlopen.call_args.args[0]
    assert parse_qs(request.data.decode())["client_secret"] == [_VALUE]
    fetch.assert_called_once_with(_REF)


@pytest.mark.parametrize(
    "ref",
    [
        "aiw/sso/tenant_ab/oidc",
        "aiw/sso/TENANT_A/oidc",
        "other/tenant_a/oidc",
        "arn:aws:secretsmanager:region:account:secret:aiw/sso/tenant_a/oidc",
        "aiw/sso/tenant_a/../oidc",
        "aiw/sso/tenant_a/a..b",
        "aiw/sso/tenant_a/",
        "aiw/sso/tenant_a/nested/key",
        "",
        None,
    ],
)
def test_invalid_reference_fails_before_fetch_or_token_request(config, ref):
    config["client_secret_ref"] = ref
    with pytest.raises(oidc.SSOError, match="invalid") as error:
        _callback()
    if ref:
        assert ref not in str(error.value)


def test_fetch_failure_stops_the_login_and_hides_details(config, monkeypatch):
    fetch = Mock(side_effect=RuntimeError(f"{_REF} {_VALUE}"))
    monkeypatch.setattr(secrets, "fetch_secret_string", fetch)
    with pytest.raises(oidc.SSOError, match="resolve") as error:
        _callback()
    assert _REF not in str(error.value)
    assert _VALUE not in str(error.value)
    assert error.value.__suppress_context__


def test_disabled_managed_secrets_refuses_reference(config, monkeypatch):
    monkeypatch.setattr(get_settings(), "managed_secrets_enabled", False)
    with pytest.raises(oidc.SSOError, match="managed secrets"):
        _callback()


@pytest.mark.parametrize("use_reference", [True, False])
def test_hs256_uses_exchange_secret(config, monkeypatch, use_reference):
    if not use_reference:
        del config["client_secret_ref"]
        monkeypatch.setattr(get_settings(), "managed_secrets_enabled", False)
    key = _VALUE if use_reference else config["client_secret"]
    fetch = Mock(return_value=_VALUE)
    monkeypatch.setattr(secrets, "fetch_secret_string", fetch)
    claims = {"iss": config["issuer"], "aud": config["client_id"], "nonce": "different"}
    exchange = Mock(return_value={"id_token": jwt.encode(claims, key, algorithm="HS256")})
    monkeypatch.setattr(oidc, "exchange_code_for_tokens", exchange)

    # A nonce mismatch is checked only after signature verification.
    with pytest.raises(oidc.SSOError, match="nonce"):
        _callback()
    assert exchange.call_args.kwargs["client_secret"] == key
    assert fetch.call_count == int(use_reference)


def test_a_refused_login_state_starts_no_secret_read(config, monkeypatch):
    monkeypatch.setattr(oidc, "_consume_state", Mock(side_effect=oidc.SSOError("unknown SSO state")))
    with pytest.raises(oidc.SSOError, match="unknown SSO state"):
        _callback()


def test_the_loader_returns_the_exact_stored_value(monkeypatch):
    aws = Mock()
    aws.get_secret_value.return_value = {"SecretString": _VALUE}
    monkeypatch.setitem(sys.modules, "boto3", Mock(client=Mock(return_value=aws)))
    assert secrets.fetch_secret_string(_REF) == _VALUE
