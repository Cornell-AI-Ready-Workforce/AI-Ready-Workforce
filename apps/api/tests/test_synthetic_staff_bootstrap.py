from __future__ import annotations

import hashlib
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.db.session import SessionLocal
from app.models.identity import (
    MembershipModel,
    SyntheticStaffAccessModel,
    UserModel,
)
from app.models.organizations import (
    OrganizationModel,
)
from app.services.org_directory import ensure_dedicated_organization
from app.core.staff_identity import (
    SYNTHETIC_STAFF_TOKEN_PREFIX,
    resolve_synthetic_staff_token,
)
from app.services.synthetic_staff_bootstrap import (
    SYNTHETIC_STAFF_USER_ID,
    SyntheticStaffBootstrapConfig,
    SyntheticStaffBootstrapError,
    SyntheticStaffBootstrapResult,
    bootstrap_synthetic_staff,
    reissue_synthetic_staff,
    revoke_synthetic_staff,
)
from scripts import bootstrap_synthetic_staff as bootstrap_script


HANDOFF_SECRET_ARN = (
    "arn:aws:secretsmanager:us-east-1:123456789012:"
    "secret:aiw/staging/synthetic-staff-token-AbCdEf"
)


# Issue times track the clock: the resolver checks expiry against real time,
# so fixed calendar dates expire and turn the resolve assertions into failures.
_ISSUED_AT = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
_REISSUED_AT = _ISSUED_AT + timedelta(hours=1)


def _config() -> SyntheticStaffBootstrapConfig:
    return SyntheticStaffBootstrapConfig(
        runtime_env="production",
        deploy_tier="dedicated",
        synthetic_staging=True,
        bootstrap_auth_enabled=False,
        tenant_id="org_aiw-demo",
        tenant_slug="aiw-demo",
        handoff_secret_arn=HANDOFF_SECRET_ARN,
        aws_region="us-east-1",
        aws_account_id="123456789012",
    )


def _seed_tenant() -> None:
    ensure_dedicated_organization(
        "org_aiw-demo",
        slug="aiw-demo",
        name="AIW Demo",
    )


def _identity_counts() -> tuple[int, int, int]:
    with SessionLocal() as db:
        return (
            len(db.scalars(select(UserModel)).all()),
            len(db.scalars(select(MembershipModel)).all()),
            len(db.scalars(select(SyntheticStaffAccessModel)).all()),
        )


def _open_resolver_gates(monkeypatch) -> None:
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "runtime_env", "production")
    monkeypatch.setattr(settings, "deploy_tier", "dedicated")
    monkeypatch.setattr(settings, "synthetic_staging", True)
    monkeypatch.setattr(settings, "bootstrap_auth_enabled", False)
    monkeypatch.setattr(settings, "dedicated_tenant_id", "org_aiw-demo")
    monkeypatch.setattr(settings, "dedicated_tenant_slug", "aiw-demo")


@pytest.mark.parametrize(
    "field,value,error",
    [
        ("runtime_env", "dev", "runtime environment must be production"),
        ("deploy_tier", "shared", "deploy tier must be dedicated"),
        ("synthetic_staging", False, "synthetic staging flag must be true"),
        ("bootstrap_auth_enabled", True, "bootstrap auth must be disabled"),
        ("tenant_id", "", "dedicated tenant id is required"),
        ("tenant_slug", "", "dedicated tenant slug is required"),
        ("handoff_secret_arn", "", "handoff secret ARN is required"),
        ("aws_region", "", "AWS region is required"),
        ("aws_account_id", "", "AWS account id is required"),
    ],
)
def test_synthetic_staff_bootstrap_guard_fails_before_mutation(
    client,
    field,
    value,
    error,
):
    _seed_tenant()
    secret_writes: list[str] = []

    def secret_writer(*, secret_id: str, secret_value: str, region: str) -> None:
        del secret_id, region
        secret_writes.append(secret_value)

    with pytest.raises(SyntheticStaffBootstrapError, match=error):
        bootstrap_synthetic_staff(
            replace(_config(), **{field: value}),
            secret_writer=secret_writer,
        )

    assert _identity_counts() == (0, 0, 0)
    assert secret_writes == []


def test_synthetic_staff_bootstrap_environment_contract_is_explicit():
    environ = {
        "AIW_RUNTIME_ENV": "production",
        "AIW_DEPLOY_TIER": "dedicated",
        "AIW_SYNTHETIC_STAGING": "true",
        "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
        "AIW_DEDICATED_TENANT_ID": "org_aiw-demo",
        "AIW_DEDICATED_TENANT_SLUG": "aiw-demo",
        "AIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN": HANDOFF_SECRET_ARN,
        "AIW_AWS_REGION": "us-east-1",
        "AIW_AWS_ACCOUNT_ID": "123456789012",
    }

    assert SyntheticStaffBootstrapConfig.from_environ(environ) == _config()

    with pytest.raises(
        SyntheticStaffBootstrapError,
        match="AIW_SYNTHETIC_STAGING must be exactly true or false",
    ):
        SyntheticStaffBootstrapConfig.from_environ(
            {**environ, "AIW_SYNTHETIC_STAGING": "1"}
        )


def test_synthetic_staff_resolver_is_default_closed_without_database_access(
    client,
    monkeypatch,
):
    from app.core import staff_identity

    for name in (
        "AIW_RUNTIME_ENV",
        "AIW_DEPLOY_TIER",
        "AIW_SYNTHETIC_STAGING",
        "AIW_BOOTSTRAP_AUTH_ENABLED",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = Settings()
    assert (
        settings.runtime_env,
        settings.deploy_tier,
        settings.synthetic_staging,
        settings.bootstrap_auth_enabled,
    ) == ("dev", "shared", False, True)
    monkeypatch.setattr(staff_identity, "get_settings", lambda: settings)

    def fail_if_database_is_accessed():
        raise AssertionError("inert synthetic staff resolver accessed the database")

    monkeypatch.setattr(
        staff_identity,
        "SessionLocal",
        fail_if_database_is_accessed,
    )
    raw_token = f"{SYNTHETIC_STAFF_TOKEN_PREFIX}{'a' * 43}"

    assert resolve_synthetic_staff_token(raw_token) is None
    response = client.get(
        "/v1/auth/session",
        headers={"Authorization": f"Bearer {raw_token}"},
    )
    assert response.status_code == 401


def test_synthetic_staff_resolver_is_inert_when_three_of_four_gates_are_open(
    monkeypatch,
):
    from app.core import staff_identity

    settings = Settings(
        runtime_env="production",
        deploy_tier="dedicated",
        synthetic_staging=True,
        bootstrap_auth_enabled=True,
    )
    monkeypatch.setattr(staff_identity, "get_settings", lambda: settings)

    def fail_if_database_is_accessed():
        raise AssertionError("inert synthetic staff resolver accessed the database")

    monkeypatch.setattr(
        staff_identity,
        "SessionLocal",
        fail_if_database_is_accessed,
    )
    raw_token = f"{SYNTHETIC_STAFF_TOKEN_PREFIX}{'a' * 43}"

    assert resolve_synthetic_staff_token(raw_token) is None


def test_synthetic_staff_gates_treat_lenient_truthy_as_strict_false(
    monkeypatch,
):
    from app.core import staff_identity

    monkeypatch.setenv("AIW_SYNTHETIC_STAGING", "1")
    settings = Settings(
        runtime_env="production",
        deploy_tier="dedicated",
        bootstrap_auth_enabled=False,
    )
    monkeypatch.setattr(staff_identity, "get_settings", lambda: settings)

    def fail_if_database_is_accessed():
        raise AssertionError("strict-false resolver accessed the database")

    monkeypatch.setattr(
        staff_identity,
        "SessionLocal",
        fail_if_database_is_accessed,
    )

    raw_token = f"{SYNTHETIC_STAFF_TOKEN_PREFIX}{'a' * 43}"
    assert resolve_synthetic_staff_token(raw_token) is None
    with pytest.raises(
        SyntheticStaffBootstrapError,
        match="AIW_SYNTHETIC_STAGING must be exactly true or false",
    ):
        SyntheticStaffBootstrapConfig.from_environ(
            {
                "AIW_SYNTHETIC_STAGING": "1",
                "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
            }
        )


def test_synthetic_staff_bootstrap_requires_preexisting_exact_tenant(client):
    secret_writes: list[str] = []

    with pytest.raises(
        SyntheticStaffBootstrapError,
        match="synthetic staging tenant does not exist",
    ):
        bootstrap_synthetic_staff(
            _config(),
            secret_writer=lambda **kwargs: secret_writes.append(
                kwargs["secret_value"]
            ),
        )

    assert _identity_counts() == (0, 0, 0)
    assert secret_writes == []


def test_synthetic_staff_bootstrap_allows_one_issuance_and_never_outputs_token(
    client,
    capsys,
):
    _seed_tenant()
    secret_writes: list[dict[str, str]] = []

    def secret_writer(*, secret_id: str, secret_value: str, region: str) -> None:
        secret_writes.append(
            {
                "secret_id": secret_id,
                "secret_value": secret_value,
                "region": region,
            }
        )

    result = bootstrap_synthetic_staff(
        _config(),
        secret_writer=secret_writer,
    )

    assert result.tenant_id == "org_aiw-demo"
    assert result.user_id == SYNTHETIC_STAFF_USER_ID
    assert result.expires_at > datetime.now(timezone.utc)
    assert len(secret_writes) == 1
    raw_token = secret_writes[0]["secret_value"]
    assert secret_writes[0]["secret_id"] == HANDOFF_SECRET_ARN
    assert secret_writes[0]["region"] == "us-east-1"
    assert raw_token not in repr(result)
    captured = capsys.readouterr()
    assert raw_token not in captured.out
    assert raw_token not in captured.err
    assert raw_token.startswith(SYNTHETIC_STAFF_TOKEN_PREFIX)

    with SessionLocal() as db:
        user = db.get(UserModel, SYNTHETIC_STAFF_USER_ID)
        access = db.get(SyntheticStaffAccessModel, "org_aiw-demo")
        membership = db.scalar(
            select(MembershipModel).where(
                MembershipModel.organization_id == "org_aiw-demo",
                MembershipModel.user_id == SYNTHETIC_STAFF_USER_ID,
            )
        )
        assert user is not None and user.is_active is True
        assert user.email.endswith(".invalid")
        assert membership is not None and membership.is_active is True
        assert membership.role == "admin"
        assert access is not None and access.revoked_at is None
        assert access.token_hash == hashlib.sha256(raw_token.encode()).hexdigest()

    with pytest.raises(
        SyntheticStaffBootstrapError,
        match="synthetic staff bootstrap was already issued",
    ):
        bootstrap_synthetic_staff(
            _config(),
            secret_writer=secret_writer,
        )
    assert len(secret_writes) == 1


def test_reissue_synthetic_staff_on_fresh_tenant_issues_access(
    client,
    monkeypatch,
):
    _seed_tenant()
    secret_values: list[str] = []
    issued_at = _REISSUED_AT

    result = reissue_synthetic_staff(
        _config(),
        secret_writer=lambda **kwargs: secret_values.append(
            kwargs["secret_value"]
        ),
        now=issued_at,
    )

    assert _identity_counts() == (1, 1, 1)
    assert result.expires_at - issued_at == timedelta(days=7)
    _open_resolver_gates(monkeypatch)
    resolved = resolve_synthetic_staff_token(secret_values[-1])
    assert resolved is not None
    assert resolved.user_id == SYNTHETIC_STAFF_USER_ID
    assert resolved.organization_id == "org_aiw-demo"


def test_reissue_synthetic_staff_rotates_existing_access_in_place(
    client,
    monkeypatch,
):
    _seed_tenant()
    secret_values: list[str] = []
    bootstrap_synthetic_staff(
        _config(),
        secret_writer=lambda **kwargs: secret_values.append(
            kwargs["secret_value"]
        ),
        now=_ISSUED_AT,
    )
    old_raw_token = secret_values[-1]
    with SessionLocal() as db:
        old_access = db.get(SyntheticStaffAccessModel, "org_aiw-demo")
        assert old_access is not None
        old_user_id = old_access.user_id
        old_membership_id = old_access.membership_id
        old_token_hash = old_access.token_hash

    reissued_at = _REISSUED_AT
    result = reissue_synthetic_staff(
        _config(),
        secret_writer=lambda **kwargs: secret_values.append(
            kwargs["secret_value"]
        ),
        now=reissued_at,
    )
    new_raw_token = secret_values[-1]

    assert _identity_counts() == (1, 1, 1)
    assert result.user_id == old_user_id
    assert result.membership_id == old_membership_id
    assert secret_values == [old_raw_token, new_raw_token]
    assert new_raw_token != old_raw_token
    with SessionLocal() as db:
        access = db.get(SyntheticStaffAccessModel, "org_aiw-demo")
        assert access is not None
        assert access.user_id == old_user_id
        assert access.membership_id == old_membership_id
        assert access.token_hash != old_token_hash
        assert access.token_hash == hashlib.sha256(
            new_raw_token.encode()
        ).hexdigest()
        assert access.expires_at - access.issued_at == timedelta(days=7)

    _open_resolver_gates(monkeypatch)
    assert resolve_synthetic_staff_token(old_raw_token) is None
    assert resolve_synthetic_staff_token(new_raw_token) is not None


def test_reissue_synthetic_staff_reactivates_revoked_access(
    client,
    monkeypatch,
):
    _seed_tenant()
    secret_values: list[str] = []

    def secret_writer(*, secret_id: str, secret_value: str, region: str) -> None:
        del secret_id, region
        secret_values.append(secret_value)

    bootstrap_synthetic_staff(_config(), secret_writer=secret_writer)
    revoke_synthetic_staff(_config(), secret_writer=secret_writer)

    reissued_at = _REISSUED_AT
    reissue_synthetic_staff(
        _config(),
        secret_writer=secret_writer,
        now=reissued_at,
    )
    new_raw_token = secret_values[-1]

    with SessionLocal() as db:
        access = db.get(SyntheticStaffAccessModel, "org_aiw-demo")
        assert access is not None
        user = db.get(UserModel, access.user_id)
        membership = db.get(MembershipModel, access.membership_id)
        assert access.revoked_at is None
        assert user is not None and user.is_active is True
        assert membership is not None and membership.is_active is True
        assert user.updated_at == reissued_at
        assert membership.updated_at == reissued_at

    _open_resolver_gates(monkeypatch)
    assert resolve_synthetic_staff_token(new_raw_token) is not None


def test_synthetic_staff_issue_and_reissue_use_seven_day_ttl(client):
    _seed_tenant()
    secret_values: list[str] = []
    issued_at = _ISSUED_AT
    issue_result = bootstrap_synthetic_staff(
        _config(),
        secret_writer=lambda **kwargs: secret_values.append(
            kwargs["secret_value"]
        ),
        now=issued_at,
    )

    assert issue_result.expires_at - issued_at == timedelta(days=7)

    reissued_at = _REISSUED_AT
    reissue_result = reissue_synthetic_staff(
        _config(),
        secret_writer=lambda **kwargs: secret_values.append(
            kwargs["secret_value"]
        ),
        now=reissued_at,
    )

    assert reissue_result.expires_at - reissued_at == timedelta(days=7)


def test_reissue_synthetic_staff_commits_rotation_before_handoff_failure(client):
    _seed_tenant()
    secret_values: list[str] = []
    bootstrap_synthetic_staff(
        _config(),
        secret_writer=lambda **kwargs: secret_values.append(
            kwargs["secret_value"]
        ),
    )
    with SessionLocal() as db:
        access = db.get(SyntheticStaffAccessModel, "org_aiw-demo")
        assert access is not None
        old_token_hash = access.token_hash

    failed_secret_values: list[str] = []

    def fail_write(*, secret_id: str, secret_value: str, region: str) -> None:
        del secret_id, region
        failed_secret_values.append(secret_value)
        raise RuntimeError("handoff unavailable")

    reissued_at = _REISSUED_AT
    with pytest.raises(
        SyntheticStaffBootstrapError,
        match="synthetic staff token handoff failed",
    ) as exc_info:
        reissue_synthetic_staff(
            _config(),
            secret_writer=fail_write,
            now=reissued_at,
        )

    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert len(failed_secret_values) == 1
    with SessionLocal() as db:
        access = db.get(SyntheticStaffAccessModel, "org_aiw-demo")
        assert access is not None
        assert access.token_hash != old_token_hash
        assert access.token_hash == hashlib.sha256(
            failed_secret_values[0].encode()
        ).hexdigest()
        assert access.issued_at == reissued_at
        assert access.expires_at - access.issued_at == timedelta(days=7)


def test_synthetic_staff_script_accepts_reissue_action(
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(
        sys,
        "argv",
        ["bootstrap_synthetic_staff.py", "--action", "reissue"],
    )
    for name, value in {
        "AIW_RUNTIME_ENV": "production",
        "AIW_DEPLOY_TIER": "dedicated",
        "AIW_SYNTHETIC_STAGING": "true",
        "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
        "AIW_DEDICATED_TENANT_ID": "org_aiw-demo",
        "AIW_DEDICATED_TENANT_SLUG": "aiw-demo",
        "AIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN": HANDOFF_SECRET_ARN,
        "AIW_AWS_REGION": "us-east-1",
        "AIW_AWS_ACCOUNT_ID": "123456789012",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(
        bootstrap_script,
        "reissue_synthetic_staff",
        lambda config: SyntheticStaffBootstrapResult(
            tenant_id=config.tenant_id,
            user_id=SYNTHETIC_STAFF_USER_ID,
            membership_id="membership-1",
            expires_at=datetime(2026, 9, 8, 13, 0, tzinfo=timezone.utc),
        ),
    )

    assert bootstrap_script.main() == 0
    assert capsys.readouterr().out == (
        "synthetic-staff-bootstrap: ISSUED tenant=org_aiw-demo "
        "user=synthetic_staging_gate_admin "
        "expires_at=2026-09-08T13:00:00+00:00 "
        "handoff=secretsmanager\n"
    )


def test_synthetic_staff_access_is_immediately_revocable(
    client,
    monkeypatch,
):
    _seed_tenant()
    secret_values: list[str] = []

    def secret_writer(*, secret_id: str, secret_value: str, region: str) -> None:
        del secret_id, region
        secret_values.append(secret_value)

    bootstrap_synthetic_staff(_config(), secret_writer=secret_writer)
    raw_token = secret_values[-1]
    headers = {"Authorization": f"Bearer {raw_token}"}

    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "runtime_env", "production")
    monkeypatch.setattr(settings, "deploy_tier", "dedicated")
    monkeypatch.setattr(settings, "synthetic_staging", True)
    monkeypatch.setattr(settings, "bootstrap_auth_enabled", False)
    monkeypatch.setattr(settings, "dedicated_tenant_id", "org_aiw-demo")
    monkeypatch.setattr(settings, "dedicated_tenant_slug", "aiw-demo")

    active = client.get("/v1/auth/session", headers=headers)
    assert active.status_code == 200
    assert active.json()["user_id"] == SYNTHETIC_STAFF_USER_ID

    revoke_synthetic_staff(_config(), secret_writer=secret_writer)

    revoked = client.get("/v1/auth/session", headers=headers)
    assert revoked.status_code == 401
    assert secret_values[-1] == "REVOKED"

    revoke_synthetic_staff(_config(), secret_writer=secret_writer)
    assert secret_values[-1] == "REVOKED"


@pytest.mark.parametrize("status", ["suspended", "archived"])
def test_synthetic_staff_token_refuses_inactive_organization(client, monkeypatch, status):
    _seed_tenant()
    secret_values: list[str] = []
    bootstrap_synthetic_staff(_config(), secret_writer=lambda **kwargs: secret_values.append(kwargs["secret_value"]))
    _open_resolver_gates(monkeypatch)
    headers = {"Authorization": f"Bearer {secret_values[-1]}"}
    assert client.get("/v1/auth/session", headers=headers).status_code == 200

    with SessionLocal.begin() as db:
        db.get(OrganizationModel, "org_aiw-demo").status = status

    assert client.get("/v1/auth/session", headers=headers).status_code == 401


def test_synthetic_staff_access_expires_server_side_while_secret_stays_current(
    client,
    monkeypatch,
):
    _seed_tenant()
    secret_versions: dict[str, dict[str, object]] = {}

    def secret_writer(*, secret_id: str, secret_value: str, region: str) -> None:
        assert region == "us-east-1"
        secret_versions[secret_id] = {
            "value": secret_value,
            "stages": {"AWSCURRENT"},
        }

    bootstrap_synthetic_staff(_config(), secret_writer=secret_writer)
    raw_token = str(secret_versions[HANDOFF_SECRET_ARN]["value"])

    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "runtime_env", "production")
    monkeypatch.setattr(settings, "deploy_tier", "dedicated")
    monkeypatch.setattr(settings, "synthetic_staging", True)
    monkeypatch.setattr(settings, "bootstrap_auth_enabled", False)
    monkeypatch.setattr(settings, "dedicated_tenant_id", "org_aiw-demo")
    monkeypatch.setattr(settings, "dedicated_tenant_slug", "aiw-demo")

    with SessionLocal() as db:
        access = db.get(SyntheticStaffAccessModel, "org_aiw-demo")
        assert access is not None and access.revoked_at is None
        access.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()

    current_secret_version = {
        "value": raw_token,
        "stages": {"AWSCURRENT"},
    }
    assert secret_versions[HANDOFF_SECRET_ARN] == current_secret_version
    assert resolve_synthetic_staff_token(raw_token) is None

    response = client.get(
        "/v1/auth/session",
        headers={"Authorization": f"Bearer {raw_token}"},
    )
    assert response.status_code == 401
    assert secret_versions[HANDOFF_SECRET_ARN] == current_secret_version


def test_synthetic_staff_bootstrap_rolls_back_when_handoff_write_fails(client):
    _seed_tenant()

    def fail_write(*, secret_id: str, secret_value: str, region: str) -> None:
        del secret_id, region
        raise RuntimeError(secret_value)

    with pytest.raises(
        SyntheticStaffBootstrapError,
        match="synthetic staff token handoff failed",
    ) as exc_info:
        bootstrap_synthetic_staff(_config(), secret_writer=fail_write)

    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert _identity_counts() == (0, 0, 0)


def test_synthetic_staff_auth_database_failure_is_explicit(
    client,
    monkeypatch,
):
    _seed_tenant()
    secret_values: list[str] = []
    bootstrap_synthetic_staff(
        _config(),
        secret_writer=lambda **kwargs: secret_values.append(
            kwargs["secret_value"]
        ),
    )

    from app.core.config import get_settings
    from app.core import staff_identity

    settings = get_settings()
    monkeypatch.setattr(settings, "runtime_env", "production")
    monkeypatch.setattr(settings, "deploy_tier", "dedicated")
    monkeypatch.setattr(settings, "synthetic_staging", True)
    monkeypatch.setattr(settings, "bootstrap_auth_enabled", False)
    monkeypatch.setattr(settings, "dedicated_tenant_id", "org_aiw-demo")
    monkeypatch.setattr(settings, "dedicated_tenant_slug", "aiw-demo")

    def unavailable_session():
        raise SQLAlchemyError("database detail")

    monkeypatch.setattr(staff_identity, "SessionLocal", unavailable_session)
    response = client.get(
        "/v1/auth/session",
        headers={"Authorization": f"Bearer {secret_values[-1]}"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "synthetic staff authentication unavailable"
    assert secret_values[-1] not in response.text


@pytest.mark.parametrize(
    "field,value,error",
    [
        (
            "handoff_secret_arn",
            "arn:aws:secretsmanager:us-west-2:123456789012:"
            "secret:aiw/staging/synthetic-staff-token-AbCdEf",
            "handoff secret ARN region must match AWS region",
        ),
        (
            "handoff_secret_arn",
            "arn:aws:secretsmanager:us-east-1:999999999999:"
            "secret:aiw/staging/synthetic-staff-token-AbCdEf",
            "handoff secret ARN account must match AWS account id",
        ),
        (
            "handoff_secret_arn",
            "arn:aws:secretsmanager:us-east-1:123456789012:"
            "secret:aiw/staging/other-secret-AbCdEf",
            "handoff secret ARN must name the synthetic staging token secret",
        ),
    ],
)
def test_synthetic_staff_bootstrap_rejects_wrong_handoff_arn_before_mutation(
    client,
    field,
    value,
    error,
):
    _seed_tenant()
    secret_writes: list[str] = []

    with pytest.raises(SyntheticStaffBootstrapError, match=error):
        bootstrap_synthetic_staff(
            replace(_config(), **{field: value}),
            secret_writer=lambda **kwargs: secret_writes.append(
                kwargs["secret_value"]
            ),
        )

    assert _identity_counts() == (0, 0, 0)
    assert secret_writes == []


def test_synthetic_staff_revocation_stays_effective_when_handoff_clear_fails(
    client,
    monkeypatch,
):
    _seed_tenant()
    secret_values: list[str] = []
    bootstrap_synthetic_staff(
        _config(),
        secret_writer=lambda **kwargs: secret_values.append(
            kwargs["secret_value"]
        ),
    )
    raw_token = secret_values[-1]

    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "runtime_env", "production")
    monkeypatch.setattr(settings, "deploy_tier", "dedicated")
    monkeypatch.setattr(settings, "synthetic_staging", True)
    monkeypatch.setattr(settings, "bootstrap_auth_enabled", False)
    monkeypatch.setattr(settings, "dedicated_tenant_id", "org_aiw-demo")
    monkeypatch.setattr(settings, "dedicated_tenant_slug", "aiw-demo")

    def fail_clear(*, secret_id: str, secret_value: str, region: str) -> None:
        del secret_id, region
        raise RuntimeError(secret_value)

    with pytest.raises(
        SyntheticStaffBootstrapError,
        match="revocation committed but handoff clearing failed",
    ) as exc_info:
        revoke_synthetic_staff(_config(), secret_writer=fail_clear)

    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    response = client.get(
        "/v1/auth/session",
        headers={"Authorization": f"Bearer {raw_token}"},
    )
    assert response.status_code == 401

    revoke_synthetic_staff(
        _config(),
        secret_writer=lambda **kwargs: secret_values.append(
            kwargs["secret_value"]
        ),
    )
    assert secret_values[-1] == "REVOKED"


def test_synthetic_staff_auth_second_verification_database_failure_is_503(
    client,
    monkeypatch,
):
    _seed_tenant()
    secret_values: list[str] = []
    bootstrap_synthetic_staff(
        _config(),
        secret_writer=lambda **kwargs: secret_values.append(
            kwargs["secret_value"]
        ),
    )

    from app.core.config import get_settings
    from app.core import staff_identity

    settings = get_settings()
    monkeypatch.setattr(settings, "runtime_env", "production")
    monkeypatch.setattr(settings, "deploy_tier", "dedicated")
    monkeypatch.setattr(settings, "synthetic_staging", True)
    monkeypatch.setattr(settings, "bootstrap_auth_enabled", False)
    monkeypatch.setattr(settings, "dedicated_tenant_id", "org_aiw-demo")
    monkeypatch.setattr(settings, "dedicated_tenant_slug", "aiw-demo")

    real_session_local = staff_identity.SessionLocal
    calls = 0

    def fail_second_verification():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise SQLAlchemyError("database detail")
        return real_session_local()

    monkeypatch.setattr(
        staff_identity,
        "SessionLocal",
        fail_second_verification,
    )
    response = client.get(
        "/v1/auth/session",
        headers={"Authorization": f"Bearer {secret_values[-1]}"},
    )

    # Middleware verifies once per request; the next request must recheck the
    # authentication store even when the previous request succeeded.
    assert calls == 1
    assert response.status_code == 200
    response = client.get(
        "/v1/auth/session",
        headers={"Authorization": f"Bearer {secret_values[-1]}"},
    )
    assert calls == 2
    assert response.status_code == 503
    assert response.json()["detail"] == "synthetic staff authentication unavailable"
    assert secret_values[-1] not in response.text
