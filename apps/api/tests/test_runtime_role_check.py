from __future__ import annotations

import pytest

from scripts.check_runtime_role import (
    OwnerIdentity,
    RuntimeRoleCheckError,
    RuntimeRoleConfig,
    RuntimeRoleFacts,
    validate_runtime_role_config,
    validate_runtime_role_health,
    validate_runtime_only_health,
)


OWNER_URL = "postgresql+psycopg://aiw:aiw@localhost:5433/aiw_demo"
RUNTIME_URL = "postgresql+psycopg://aiw_app:aiw_app@localhost:5433/aiw_demo"


def _healthy_facts(**overrides: object) -> RuntimeRoleFacts:
    values: dict[str, object] = {
        "current_user": "aiw_app",
        "database_name": "aiw_demo",
        "is_superuser": False,
        "can_bypass_rls": False,
        "can_create_database": False,
        "can_create_role": False,
        "can_replicate": False,
        "owns_public_objects": 0,
        "can_create_public_schema": False,
        "has_organizations_table": True,
        "can_select_organizations": True,
        "can_insert_organizations": True,
        "can_update_organizations": True,
        "can_delete_organizations": True,
    }
    values.update(overrides)
    return RuntimeRoleFacts(**values)


def test_runtime_role_config_requires_split_postgres_urls() -> None:
    config = validate_runtime_role_config(
        owner_url=OWNER_URL,
        runtime_url=RUNTIME_URL,
    )

    assert config.owner_user == "aiw"
    assert config.runtime_user == "aiw_app"


def test_runtime_role_config_rejects_missing_owner_url() -> None:
    with pytest.raises(RuntimeRoleCheckError, match="AIW_DATABASE_OWNER_URL must be set"):
        validate_runtime_role_config(owner_url="", runtime_url=RUNTIME_URL)


def test_runtime_role_config_rejects_owner_url_reused_for_runtime() -> None:
    with pytest.raises(RuntimeRoleCheckError, match="must use different Postgres users"):
        validate_runtime_role_config(owner_url=OWNER_URL, runtime_url=OWNER_URL)


def test_runtime_role_health_accepts_locked_down_runtime_role() -> None:
    config = RuntimeRoleConfig(
        owner_url=OWNER_URL,
        runtime_url=RUNTIME_URL,
        owner_user="aiw",
        runtime_user="aiw_app",
    )
    owner = OwnerIdentity(current_user="aiw", database_name="aiw_demo")

    validate_runtime_role_health(config=config, owner=owner, runtime=_healthy_facts())


def test_runtime_only_health_accepts_locked_down_expected_role() -> None:
    validate_runtime_only_health(
        runtime=_healthy_facts(),
        expected_runtime_role="aiw_app",
    )


def test_runtime_only_health_rejects_unexpected_database_identity() -> None:
    with pytest.raises(RuntimeRoleCheckError, match="expected runtime role aiw_app"):
        validate_runtime_only_health(
            runtime=_healthy_facts(current_user="postgres"),
            expected_runtime_role="aiw_app",
        )


@pytest.mark.parametrize(
    ("field", "message"),
    (
        ("is_superuser", "must not be SUPERUSER"),
        ("can_bypass_rls", "must not have BYPASSRLS"),
        ("can_create_database", "must not have CREATEDB"),
        ("can_create_role", "must not have CREATEROLE"),
        ("can_replicate", "must not have REPLICATION"),
    ),
)
def test_runtime_role_health_rejects_privileged_flags(field: str, message: str) -> None:
    config = RuntimeRoleConfig(
        owner_url=OWNER_URL,
        runtime_url=RUNTIME_URL,
        owner_user="aiw",
        runtime_user="aiw_app",
    )
    owner = OwnerIdentity(current_user="aiw", database_name="aiw_demo")

    with pytest.raises(RuntimeRoleCheckError, match=message):
        validate_runtime_role_health(
            config=config,
            owner=owner,
            runtime=_healthy_facts(**{field: True}),
        )


def test_runtime_role_health_rejects_runtime_schema_ownership_or_create() -> None:
    config = RuntimeRoleConfig(
        owner_url=OWNER_URL,
        runtime_url=RUNTIME_URL,
        owner_user="aiw",
        runtime_user="aiw_app",
    )
    owner = OwnerIdentity(current_user="aiw", database_name="aiw_demo")

    with pytest.raises(RuntimeRoleCheckError, match="must not own public schema objects"):
        validate_runtime_role_health(
            config=config,
            owner=owner,
            runtime=_healthy_facts(owns_public_objects=2),
        )

    with pytest.raises(RuntimeRoleCheckError, match="must not have CREATE on schema public"):
        validate_runtime_role_health(
            config=config,
            owner=owner,
            runtime=_healthy_facts(can_create_public_schema=True),
        )


def test_runtime_role_health_rejects_missing_migration_or_dml_grants() -> None:
    config = RuntimeRoleConfig(
        owner_url=OWNER_URL,
        runtime_url=RUNTIME_URL,
        owner_user="aiw",
        runtime_user="aiw_app",
    )
    owner = OwnerIdentity(current_user="aiw", database_name="aiw")

    with pytest.raises(RuntimeRoleCheckError, match="public.organizations table is missing"):
        validate_runtime_role_health(
            config=config,
            owner=owner,
            runtime=_healthy_facts(has_organizations_table=False),
        )

    with pytest.raises(RuntimeRoleCheckError, match="missing DML grants"):
        validate_runtime_role_health(
            config=config,
            owner=owner,
            runtime=_healthy_facts(can_update_organizations=False),
        )
