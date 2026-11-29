from pathlib import Path

import pytest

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

ROOT = Path(__file__).resolve().parents[3]




def test_staging_smoke_bootstrap_does_not_mutate_a_local_organization_store():
    content = (ROOT / "apps/api/scripts/staging_smoke.py").read_text(encoding="utf-8")

    assert "from app.services.org_directory import ensure_organization" not in content
    assert "ensure_organization(args.tenant_id)" not in content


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
