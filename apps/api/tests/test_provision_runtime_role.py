from __future__ import annotations

import pytest

from scripts.provision_runtime_role import (
    alter_runtime_role_sql,
    quote_pg_identifier,
    quote_pg_literal,
    runtime_url_from_owner_url,
)


def test_quote_pg_identifier_accepts_safe_role_names() -> None:
    assert quote_pg_identifier("aiw_app") == '"aiw_app"'
    assert quote_pg_identifier("tenant_2026_runtime") == '"tenant_2026_runtime"'


def test_quote_pg_identifier_rejects_unsafe_role_names() -> None:
    for role_name in ("", "aiw-app", "aiw app", "aiw;DROP"):
        with pytest.raises(ValueError, match="Postgres role name"):
            quote_pg_identifier(role_name)


def test_quote_pg_literal_escapes_password_text() -> None:
    assert quote_pg_literal("runtime-secret") == "'runtime-secret'"
    assert quote_pg_literal("run'time") == "'run''time'"


def test_quote_pg_literal_rejects_nul_bytes() -> None:
    with pytest.raises(ValueError, match="NUL"):
        quote_pg_literal("bad\x00password")


def test_runtime_url_from_owner_url_replaces_credentials() -> None:
    runtime_url = runtime_url_from_owner_url(
        "postgresql+psycopg://aiw:owner-secret@localhost:5433/aiw_demo",
        role_name="aiw_app",
        password="runtime-secret",
    )

    assert runtime_url == "postgresql+psycopg://aiw_app:runtime-secret@localhost:5433/aiw_demo"


def test_existing_role_update_does_not_request_superuser_only_attribute_changes() -> None:
    statement = alter_runtime_role_sql(role_name="aiw_app", password="runtime-secret")

    assert statement == 'ALTER ROLE "aiw_app" WITH LOGIN PASSWORD \'runtime-secret\''
    assert "SUPERUSER" not in statement
    assert "REPLICATION" not in statement


def test_provisioning_failure_does_not_disclose_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import provision_runtime_role as module

    class FailingEngine:
        def begin(self) -> object:
            raise RuntimeError("statement contained runtime-secret")

        def dispose(self) -> None:
            return None

    monkeypatch.setattr(module, "create_engine", lambda *_args, **_kwargs: FailingEngine())

    with pytest.raises(RuntimeError, match="database details suppressed") as exc_info:
        module.provision_runtime_role(
            owner_url="postgresql+psycopg://owner:secret@localhost/aiw",
            role_name="aiw_app",
            password="runtime-secret",
        )

    assert "runtime-secret" not in str(exc_info.value)
