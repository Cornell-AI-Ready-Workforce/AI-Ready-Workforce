import inspect

from scripts import load_pilot
from scripts.remote_gate_auth import resolve_remote_gate_auth


def test_load_pilot_bootstrap_does_not_mutate_a_local_organization_store():
    content = inspect.getsource(load_pilot)

    assert "from app.services.org_directory import ensure_organization" not in content
    assert "ensure_organization(args.tenant_id)" not in content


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
