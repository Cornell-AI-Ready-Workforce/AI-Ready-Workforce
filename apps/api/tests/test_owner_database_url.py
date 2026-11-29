"""AIW_DATABASE_OWNER_PASSWORD merges into a password-free AIW_DATABASE_OWNER_URL.

AWS owner one-shot tasks receive the RDS-managed master password at task
start; local stacks keep a plain owner URL.
"""

from __future__ import annotations

import sys

from psycopg.conninfo import conninfo_to_dict
import pytest
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.core.owner_database_url import (
    OwnerDatabaseUrlError,
    owner_database_url,
    with_owner_password,
)
from scripts import apply_schema_one_shot, assert_fresh_database, check_audit_prev_hash_uniqueness
from scripts import check_migration_head, check_runtime_role, provision_postgres_diagnostics, provision_runtime_role


OWNER_URL = "postgresql+psycopg://aiw_owner@db.internal:5432/aiw?sslmode=require"
MERGED_URL = "postgresql+psycopg://aiw_owner:pw-current@db.internal:5432/aiw?sslmode=require"


def test_merges_password_into_password_free_owner_url() -> None:
    assert with_owner_password(OWNER_URL, "pw-current") == MERGED_URL


def test_url_quotes_special_characters_in_password() -> None:
    password = "p@ss:w/rd%#?&= x"

    merged = with_owner_password(OWNER_URL, password)

    assert merged == (
        "postgresql+psycopg://aiw_owner:p%40ss%3Aw%2Frd%25%23%3F%26%3D%20x"
        "@db.internal:5432/aiw?sslmode=require"
    )
    assert make_url(merged).password == password
    libpq_url = "postgresql://" + merged.removeprefix("postgresql+psycopg://")
    assert conninfo_to_dict(libpq_url)["password"] == password


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://aiw_owner:pw-stale@db.internal:5432/aiw",
        "postgresql+psycopg://aiw_owner:@db.internal:5432/aiw",
    ],
)
def test_rejects_owner_url_that_already_carries_a_password(url: str) -> None:
    with pytest.raises(OwnerDatabaseUrlError, match="already carries a password") as excinfo:
        with_owner_password(url, "pw-current")

    assert "pw-" not in str(excinfo.value)
    assert "db.internal" not in str(excinfo.value)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://aiw_owner@[::1/aiw",
        # NFKC turns U+FF03 into "#"; urlsplit then names the netloc in its error.
        "postgresql+psycopg://aiw_owner@＃db.internal/aiw",
    ],
)
def test_malformed_owner_url_raises_a_fixed_message_without_chaining(url: str) -> None:
    with pytest.raises(OwnerDatabaseUrlError, match="not a valid URL") as excinfo:
        with_owner_password(url, "canary")

    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None


def test_owner_url_with_a_fragment_raises_a_fixed_message_before_parsing() -> None:
    # urllib ends the URL at "#"; SQLAlchemy and libpq read a password after it.
    url = "postgresql+psycopg://aiw_owner@db.internal/aiw?application_name=aiw#o&password=canary"

    with pytest.raises(OwnerDatabaseUrlError, match='must not contain "#"') as excinfo:
        with_owner_password(url, "pw-current")

    assert "canary" not in str(excinfo.value)
    assert "pw-current" not in str(excinfo.value)
    assert excinfo.value.__context__ is None
    assert excinfo.value.__cause__ is None


def test_without_password_returns_owner_url_unchanged() -> None:
    local_url = "postgresql+psycopg://aiw:aiw@127.0.0.1:5433/aiw_demo"

    assert with_owner_password(local_url, None) == local_url
    assert with_owner_password(None, None) is None
    assert owner_database_url({"AIW_DATABASE_OWNER_URL": local_url}) == local_url
    assert owner_database_url({}) is None


def test_rejects_password_without_owner_url_or_user() -> None:
    with pytest.raises(OwnerDatabaseUrlError, match="without AIW_DATABASE_OWNER_URL"):
        owner_database_url({"AIW_DATABASE_OWNER_PASSWORD": "pw-current"})
    with pytest.raises(OwnerDatabaseUrlError, match="must name a user"):
        with_owner_password("postgresql+psycopg://db.internal/aiw", "pw-current")


def test_settings_merge_the_owner_password(monkeypatch) -> None:
    monkeypatch.setenv("AIW_DATABASE_OWNER_URL", OWNER_URL)
    monkeypatch.setenv("AIW_DATABASE_OWNER_PASSWORD", "pw-current")

    assert Settings().database_owner_url == MERGED_URL


def test_settings_error_does_not_echo_either_password(monkeypatch) -> None:
    monkeypatch.setenv(
        "AIW_DATABASE_OWNER_URL",
        "postgresql+psycopg://aiw_owner:pw-stale@db.internal/aiw",
    )
    monkeypatch.setenv("AIW_DATABASE_OWNER_PASSWORD", "pw-current")

    with pytest.raises(OwnerDatabaseUrlError) as excinfo:
        Settings()

    assert "pw-" not in str(excinfo.value)


def test_settings_error_for_malformed_owner_url_hides_url_and_password() -> None:
    with pytest.raises(OwnerDatabaseUrlError) as excinfo:
        Settings(
            database_owner_url="postgresql+psycopg://aiw_owner@[::1/aiw",
            database_owner_password="canary",
        )

    for text in (str(excinfo.value), repr(excinfo.value)):
        assert "canary" not in text
        assert "::1" not in text


def _capture(monkeypatch, module, name: str, result: object = None) -> list[object]:
    urls: list[object] = []

    def fake(*args, **kwargs):
        urls.extend(args)
        urls.extend(value for key, value in kwargs.items() if key in {"database_url", "owner_url"})
        return result

    monkeypatch.setattr(module, name, fake)
    return urls


def test_owner_task_scripts_connect_with_the_merged_owner_url(monkeypatch) -> None:
    # The migrations task sets AIW_DATABASE_URL to the password-free owner URL.
    monkeypatch.setenv("AIW_DATABASE_URL", OWNER_URL)
    monkeypatch.setenv("AIW_DATABASE_OWNER_URL", OWNER_URL)
    monkeypatch.setenv("AIW_DATABASE_OWNER_PASSWORD", "pw-current")
    monkeypatch.setenv("AIW_RUNTIME_PASSWORD", "runtime-pw")
    receipt = apply_schema_one_shot.SchemaOneShotReceipt(filename="x.sql", sha256="0")
    facts = type("Facts", (), {"current_user": "aiw_app", "database_name": "aiw"})()
    calls = [
        (apply_schema_one_shot, "apply_schema_one_shot", receipt, ["x.sql"]),
        (provision_runtime_role, "provision_runtime_role", None, []),
        (assert_fresh_database, "assert_fresh_database", None, []),
        (provision_postgres_diagnostics, "provision", None, []),
        (check_runtime_role, "check_runtime_role", facts, []),
    ]
    for module, name, result, argv in calls:
        urls = _capture(monkeypatch, module, name, result)
        monkeypatch.setattr(sys, "argv", ["prog", *argv])

        assert module.main() == 0
        assert urls == [MERGED_URL], module.__name__

    assert check_migration_head._database_url() == MERGED_URL
    assert check_audit_prev_hash_uniqueness._database_url() == MERGED_URL
