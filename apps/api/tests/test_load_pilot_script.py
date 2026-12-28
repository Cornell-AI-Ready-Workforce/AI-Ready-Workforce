from unittest.mock import Mock, patch

import pytest

from scripts import load_pilot
from scripts.remote_gate_auth import resolve_remote_gate_auth


@pytest.mark.parametrize("mode", ["bootstrap", "deployed-staff"])
def test_load_pilot_bootstrap_uses_only_the_remote_api(monkeypatch, mode):
    base_url = "https://api.example.test"
    monkeypatch.setattr("sys.argv", ["load_pilot", "--base-url", base_url])
    if mode == "deployed-staff":
        monkeypatch.setenv("AIW_SMOKE_STAFF_TOKEN", "staff.jwt.token")
        session = Mock(status_code=200)
        session.json.return_value = {"organization_id": "tenant_load", "role": "admin"}
        auth = [session]
    else:
        monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
        token = Mock(status_code=201)
        token.json.return_value = {"access_token": "remote-token"}
        auth = [token, token]
    responses = [*auth, RuntimeError("bootstrap complete")]
    with (
        patch("app.services.org_directory.ensure_organization", side_effect=AssertionError("local provisioning")),
        patch("sqlalchemy.orm.Session.__init__", side_effect=AssertionError("local database session")),
        patch("requests.Session.request", side_effect=responses) as request,
        pytest.raises(RuntimeError, match="bootstrap complete"),
    ):
        load_pilot.main()

    if mode == "deployed-staff":
        validation = request.call_args_list[-2].kwargs
        assert validation["url"] == f"{base_url}/v1/auth/session"
        assert validation["headers"]["Authorization"] == "Bearer staff.jwt.token"
        return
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


def test_load_pilot_reads_assessment_runs_and_staff_sessions(client, hiring_specialist_headers):
    endpoints = {item.path: item for item in load_pilot._build_endpoints()}
    for path in ("/v1/assessment-runs", "/v1/auth/session"):
        endpoint = endpoints[path]
        assert endpoint.role == "hiring_specialist"
        response = client.request(endpoint.method, path, headers=hiring_specialist_headers)
        assert response.status_code == endpoint.expected_status == 200


@pytest.mark.parametrize("slow", [900, 500.001])
def test_pilot_rejects_two_slow_requests_in_24(monkeypatch, slow):
    monkeypatch.setattr("sys.argv", ["load_pilot", "--samples", "24"])
    endpoint = load_pilot._build_endpoints()[0]
    monkeypatch.setattr(load_pilot, "_build_endpoints", lambda: [endpoint])
    monkeypatch.setattr(load_pilot, "_resolve_load_tokens", lambda **kwargs: {})
    monkeypatch.setattr(load_pilot, "_prewarm_cached_endpoints", lambda *args: None)
    times = iter([100] * 22 + [slow] * 2)
    monkeypatch.setattr(load_pilot, "_run_request", lambda *args: (endpoint.name, endpoint.expected_status, next(times)))
    with pytest.raises(RuntimeError, match="p95 gate failed"):
        load_pilot.main()
