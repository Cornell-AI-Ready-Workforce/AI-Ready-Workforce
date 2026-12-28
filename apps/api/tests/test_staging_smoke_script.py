from unittest.mock import Mock, patch

import pytest

from scripts import staging_smoke
from scripts.remote_gate_auth import (
    RemoteGateAuthError,
    resolve_remote_gate_auth,
    validate_deployed_staff_session,
)
from scripts.staging_smoke import (
    BOOTSTRAP_ONLY_SMOKE_STEPS,
    SmokeRunReport,
    _build_parser,
    _emit_smoke_report,
    _select_smoke_steps,
)


@pytest.mark.parametrize("mode", ["bootstrap", "deployed-staff"])
def test_staging_smoke_bootstrap_uses_only_the_remote_api(monkeypatch, mode):
    base_url = "https://api.example.test"
    monkeypatch.setattr("sys.argv", ["staging_smoke", "--base-url", base_url])
    if mode == "deployed-staff":
        monkeypatch.setenv("AIW_SMOKE_STAFF_TOKEN", "staff.jwt.token")
        session = Mock(status_code=200)
        session.json.return_value = {"organization_id": "tenant_smoke", "role": "admin"}
        auth = [session]
    else:
        monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
        token = Mock(status_code=201)
        token.json.return_value = {"access_token": "remote-token"}
        auth = [token, token]
    ok = Mock(status_code=200)
    ok.json.return_value = {"production": False}
    responses = [ok, ok, *auth, RuntimeError("bootstrap complete")]
    with (
        patch("app.services.org_directory.ensure_organization", side_effect=AssertionError("local provisioning")),
        patch("sqlalchemy.orm.Session.__init__", side_effect=AssertionError("local database session")),
        patch("requests.Session.request", side_effect=responses) as request,
        pytest.raises(RuntimeError, match="bootstrap complete"),
    ):
        staging_smoke.main()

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


def test_staging_smoke_default_auth_mode_remains_bootstrap_full(monkeypatch):
    monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
    args = _build_parser().parse_args([])

    auth = resolve_remote_gate_auth(args)
    selection = _select_smoke_steps(auth)

    assert auth.mode == "bootstrap"
    assert auth.staff_token is None
    assert selection.mode == "bootstrap-full"
    assert selection.skipped_steps == ()
    assert set(BOOTSTRAP_ONLY_SMOKE_STEPS) <= set(selection.run_steps)


@pytest.mark.parametrize("flag", ["--staff-token-file", "--token-file"])
def test_staging_smoke_resolves_deployed_staff_token_file(
    tmp_path,
    monkeypatch,
    flag,
):
    monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
    token_file = tmp_path / "staff.jwt"
    token_file.write_text("header.payload.signature\n")
    args = _build_parser().parse_args([flag, str(token_file)])

    auth = resolve_remote_gate_auth(args)

    assert auth.mode == "deployed-staff"
    assert auth.staff_token == "header.payload.signature"
    assert "header.payload.signature" not in repr(auth)


def test_staging_smoke_resolves_direct_and_environment_token_sources(monkeypatch):
    monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
    direct = resolve_remote_gate_auth(
        _build_parser().parse_args(["--staff-token", "direct.jwt.token"])
    )
    assert direct.staff_token == "direct.jwt.token"

    monkeypatch.setenv("AIW_SMOKE_STAFF_TOKEN", "environment.jwt.token")
    environment = resolve_remote_gate_auth(_build_parser().parse_args([]))
    assert environment.staff_token == "environment.jwt.token"


@pytest.mark.parametrize(
    "argv,env_value,error",
    [
        (["--staff-token", "direct.jwt.token"], "env.jwt.token", "multiple"),
        (["--staff-token", ""], None, "must not be empty"),
        (["--staff-token", "token with spaces"], None, "whitespace"),
        ([], "", "must not be empty"),
    ],
)
def test_staging_smoke_token_sources_fail_closed(
    monkeypatch,
    argv,
    env_value,
    error,
):
    if env_value is None:
        monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
    else:
        monkeypatch.setenv("AIW_SMOKE_STAFF_TOKEN", env_value)

    with pytest.raises(RemoteGateAuthError, match=error):
        resolve_remote_gate_auth(_build_parser().parse_args(argv))


def test_staging_smoke_empty_token_file_fails_closed(tmp_path, monkeypatch):
    monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
    token_file = tmp_path / "empty.jwt"
    token_file.write_text("\n")

    with pytest.raises(RemoteGateAuthError, match="must not be empty"):
        resolve_remote_gate_auth(
            _build_parser().parse_args(["--token-file", str(token_file)])
        )


def test_staging_smoke_deployed_mode_has_exact_loud_skips(capsys):
    auth = resolve_remote_gate_auth(
        _build_parser().parse_args(["--staff-token", "staff.jwt.token"]),
        environ={},
    )
    selection = _select_smoke_steps(auth)

    assert selection.mode == "deployed-staff-subset"
    assert {item.step for item in selection.skipped_steps} == set(
        BOOTSTRAP_ONLY_SMOKE_STEPS
    )
    assert not set(BOOTSTRAP_ONLY_SMOKE_STEPS) & set(selection.run_steps)

    _emit_smoke_report(selection)
    output = capsys.readouterr().out
    for item in selection.skipped_steps:
        assert f"SKIP step={item.step}" in output
        assert f"PASS step={item.step}" not in output
    assert "mode=deployed-staff-subset" in output


def test_staging_smoke_report_preserves_partial_run_ledger(capsys):
    auth = resolve_remote_gate_auth(
        _build_parser().parse_args(["--staff-token", "staff.jwt.token"]),
        environ={},
    )
    selection = _select_smoke_steps(auth)

    report = SmokeRunReport.start(selection)
    report.record_run("health")

    output = capsys.readouterr().out
    assert "RUN step=health mode=deployed-staff-subset" in output
    assert "RUN step=meta_version" not in output
    for skipped_step in BOOTSTRAP_ONLY_SMOKE_STEPS:
        assert f"SKIP step={skipped_step}" in output
        assert f"PASS step={skipped_step}" not in output


@pytest.mark.parametrize(
    "payload,error",
    [
        ({"organization_id": "other", "role": "admin"}, "tenant mismatch"),
        (
            {"organization_id": "org_aiw-demo", "role": "hiring_specialist"},
            "admin role required",
        ),
    ],
)
def test_staging_smoke_deployed_session_preflight_fails_closed(payload, error):
    class Response:
        status_code = 200
        text = "redacted"

        @staticmethod
        def json():
            return payload

    with pytest.raises(RemoteGateAuthError, match=error):
        validate_deployed_staff_session(
            base_url="https://api.example.test",
            token="staff.jwt.token",
            tenant_id="org_aiw-demo",
            request_get=lambda *_args, **_kwargs: Response(),
        )


def test_bootstrap_smoke_waits_for_a_worker_and_completes_a_score_job(
    client, operator_headers, monkeypatch, capsys, tmp_path,
):
    import sys
    import requests
    from sqlalchemy import select
    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.models.jobs import JobRunModel
    from app.services.dev_org_cleanup import cleanup_dev_organizations
    from app.workers.main import _run_worker
    from scripts import load_pilot, staging_smoke
    from seed_test_client import connect_seed

    monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
    cleanup_dev_organizations(dry_run=False)
    tenant_id = "org_aiw-demo"
    base_url = "http://testserver"
    monkeypatch.setattr(sys, "argv", ["staging_smoke.py", "--tenant-id", tenant_id, "--base-url", base_url])
    connect_seed(monkeypatch, staging_smoke, client, operator_headers)
    settings = get_settings()
    monkeypatch.setattr(settings, "model_provider", "smoke")
    monkeypatch.setattr(settings, "git_sha", "a" * 40)
    monkeypatch.setattr(settings, "worker_heartbeat_file", str(tmp_path / "heartbeat"))
    send = requests.request
    health = []

    def send_with_worker(method, url, **kwargs):
        response = send(method, url, **kwargs)
        if url.endswith("/v1/workers/health"):
            health.append(response.json()["overall_status"])
            if len(health) == 1:
                _run_worker(settings, once=True)
        if url.endswith("/submit") and response.status_code == 200:
            _run_worker(settings, once=True)
        return response

    monkeypatch.setattr(requests, "request", send_with_worker)
    assert staging_smoke.main() == 0
    auth = resolve_remote_gate_auth(_build_parser().parse_args([]), environ={})
    load_pilot._resolve_load_tokens(
        auth=auth, base_url=base_url, bootstrap_token="aiw-bootstrap-dev", tenant_id=tenant_id,
    )
    cleanup = cleanup_dev_organizations(dry_run=True)
    assert cleanup.removed_user_ids == []
    assert cleanup.removed_tenant_ids == []
    assert staging_smoke.main() == 0
    assert health == ["degraded", "ok", "ok"]
    with SessionLocal() as db:
        jobs = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "score")).all()
        assert [job.status for job in jobs] == ["completed", "completed"]
    assert "FULL PASS" in capsys.readouterr().out
    assigned = client.get(f"/v1/operator/organizations/{tenant_id}/scenarios", headers=operator_headers)
    assert [item["scenario_slug"] for item in assigned.json()["items"]] == ["smoke-org-aiw-demo-generator-smoke"]


def test_worker_health_timeout_rejects_a_successful_http_response():
    from unittest.mock import Mock
    from scripts import staging_smoke

    admin = Mock()
    admin.get.return_value = {"overall_status": "degraded", "workers": []}
    with pytest.raises(RuntimeError, match="degraded"):
        staging_smoke.wait_for_worker(admin, timeout_seconds=0)


def test_deployed_smoke_rejects_degraded_worker_health(client, admin_headers, monkeypatch, capsys):
    import sys
    from functools import partial

    import requests
    from scripts import staging_smoke
    from seed_test_client import connect_seed

    connect_seed(monkeypatch, staging_smoke, client, admin_headers)
    monkeypatch.setenv("AIW_SMOKE_STAFF_TOKEN", admin_headers["Authorization"].removeprefix("Bearer "))
    monkeypatch.setattr(sys, "argv", ["staging_smoke.py", "--tenant-id", "tenant_a", "--base-url", "http://testserver"])
    monkeypatch.setattr(
        staging_smoke, "validate_deployed_staff_session",
        partial(validate_deployed_staff_session, request_get=requests.get),
    )
    monkeypatch.setattr(staging_smoke, "wait_for_worker", partial(staging_smoke.wait_for_worker, timeout_seconds=0))

    with pytest.raises(RuntimeError, match="overall_status=degraded"):
        staging_smoke.main()
    assert "SUBSET PASS" not in capsys.readouterr().out


@pytest.mark.parametrize("bootstrap", [True, False])
@pytest.mark.parametrize("step,bad", [
    ("verify_audit_logs", {"valid": False}), ("verify_audit_logs", {}),
    ("slo_probes", {"overall_status": "degraded"}), ("slo_probes", {}),
    ("jobs_stale_leases", {"items": [{}]}), ("jobs_stale_leases", {}), (None, None),
])
def test_smoke_checks_http_200_results(monkeypatch, capsys, bootstrap, step, bad):
    monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["smoke"] if bootstrap else ["smoke", "--staff-token", "test"])
    for name in ("_issue_token", "validate_deployed_staff_session", "operator_client", "wait_for_worker"):
        monkeypatch.setattr(staging_smoke, name, Mock())
    run = {"id": "run", "task_family_id": "family", "status": "active"}
    monkeypatch.setattr(staging_smoke, "seed_bundle", Mock(return_value=dict(run, run_id="run")))
    monkeypatch.setattr(staging_smoke, "score_assigned_run", Mock(return_value={"score_job_id": "job"}))
    checks = {"verify_audit_logs": {"valid": True}, "slo_probes": {"overall_status": "ok"},
              "jobs_stale_leases": {"items": []}}
    if step:
        checks[step] = bad
    responses = []
    for payload in ({}, {"production": False}, {"items": [run]}, {}, *checks.values()):
        response = Mock(status_code=200)
        response.json.return_value = payload
        responses.append(response)
    monkeypatch.setattr(staging_smoke.requests, "get", Mock(side_effect=responses))
    if not step:
        assert staging_smoke.main() == 0
        assert ("FULL PASS" if bootstrap else "SUBSET PASS") in capsys.readouterr().out
        return
    with pytest.raises(RuntimeError, match=step):
        staging_smoke.main()
    assert " PASS" not in capsys.readouterr().out

@pytest.mark.parametrize("version", [{"production": True}, {}])
def test_bootstrap_checks_environment_before_token_issuance(monkeypatch, version):
    monkeypatch.setattr("sys.argv", ["smoke"])
    monkeypatch.delenv("AIW_SMOKE_STAFF_TOKEN", raising=False)
    response = Mock(status_code=200)
    response.json.side_effect = [{}, version]
    monkeypatch.setattr(staging_smoke.requests, "get", Mock(return_value=response))
    monkeypatch.setattr(staging_smoke, "_issue_token", Mock(side_effect=AssertionError("unexpected bootstrap")))
    with pytest.raises(RuntimeError, match="non-production"):
        staging_smoke.main()
