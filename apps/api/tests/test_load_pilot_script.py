from unittest.mock import Mock, patch

import pytest

from scripts import load_pilot
from scripts.remote_gate_auth import resolve_remote_gate_auth


def test_load_pilot_bootstrap_uses_only_the_remote_api(monkeypatch):
    base_url = "https://api.example.test"
    monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["load_pilot", "--base-url", base_url])
    token = Mock(status_code=201)
    token.json.return_value = {"access_token": "remote-token"}
    # Stop at the first request after both bootstrap tokens have been issued.
    responses = [token, token, RuntimeError("bootstrap complete")]
    with (
        patch("app.services.org_directory.ensure_organization", side_effect=AssertionError("local provisioning")),
        patch("sqlalchemy.orm.Session.__init__", side_effect=AssertionError("local database session")),
        patch("requests.Session.request", side_effect=responses) as request,
        pytest.raises(RuntimeError, match="bootstrap complete"),
    ):
        load_pilot.main()

    assert [
        call.kwargs["json"]["role"]
        for call in request.call_args_list
        if call.kwargs.get("url") == f"{base_url}/v1/auth/token"
    ] == ["admin", "hiring_specialist"]


def test_load_pilot_deployed_mode_reuses_one_token_without_bootstrap_minting(
    monkeypatch,
):
    monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
    args = load_pilot._build_parser().parse_args(
        ["--staff-token", "staff.jwt.token"]
    )
    auth = resolve_remote_gate_auth(args)

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("bootstrap token minting must not run in deployed mode")

    tokens = load_pilot._resolve_load_tokens(
        auth=auth,
        base_url="https://api.example.test",
        bootstrap_token=args.bootstrap_token,
        tenant_id=args.tenant_id,
        token_issuer=fail_if_called,
    )

    assert tokens == {
        "admin": "staff.jwt.token",
        "hiring_specialist": "staff.jwt.token",
    }
