"""Phase 2A.5 — alembic env.py uses AIW_DATABASE_OWNER_URL when set.

Production splits the migration role from the runtime role. Migrations run
under AIW_DATABASE_OWNER_URL (table owner; can ALTER); the API runs
under AIW_DATABASE_URL (runtime; no superuser, no BYPASSRLS, no DDL).

env.py falls back to database_url for dev convenience when the owner URL
is unset.
"""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
import runpy

from alembic import context
from alembic.config import Config
import pytest

from app.core.config import get_settings


ALEMBIC_ENV = Path(__file__).resolve().parents[1] / "alembic" / "env.py"


def _selected_migration_url(
    monkeypatch: pytest.MonkeyPatch,
    *,
    database_url: str,
    database_owner_url: str | None,
) -> str:
    monkeypatch.setenv("AIW_DATABASE_URL", database_url)
    if database_owner_url is None:
        monkeypatch.delenv("AIW_DATABASE_OWNER_URL", raising=False)
    else:
        monkeypatch.setenv("AIW_DATABASE_OWNER_URL", database_owner_url)
    get_settings.cache_clear()

    config = Config()
    monkeypatch.setattr(context, "config", config, raising=False)
    monkeypatch.setattr(context, "is_offline_mode", lambda: True)
    monkeypatch.setattr(context, "configure", lambda **_kwargs: None)
    monkeypatch.setattr(context, "begin_transaction", nullcontext)
    monkeypatch.setattr(context, "run_migrations", lambda: None)

    try:
        runpy.run_path(str(ALEMBIC_ENV), run_name="_aiw_alembic_env_test")
        return config.get_main_option("sqlalchemy.url")
    finally:
        get_settings.cache_clear()


def test_alembic_env_falls_back_to_runtime_url(monkeypatch) -> None:
    migration_url = _selected_migration_url(
        monkeypatch,
        database_url="postgresql+psycopg://aiw_app:s@h/db",
        database_owner_url=None,
    )

    assert migration_url == "postgresql+psycopg://aiw_app:s@h/db"


def test_alembic_env_preserves_percent_encoded_owner_url(monkeypatch) -> None:
    migration_url = _selected_migration_url(
        monkeypatch,
        database_url="postgresql+psycopg://aiw_app:s@h/db",
        database_owner_url="postgresql+psycopg://aiw_owner:p%40ss%25word@h/db",
    )

    assert migration_url == "postgresql+psycopg://aiw_owner:p%40ss%25word@h/db"


def test_alembic_env_merges_the_injected_owner_password(monkeypatch) -> None:
    monkeypatch.setenv("AIW_DATABASE_OWNER_PASSWORD", "p@ss%word")
    migration_url = _selected_migration_url(
        monkeypatch,
        database_url="postgresql+psycopg://aiw_owner@h/db",
        database_owner_url="postgresql+psycopg://aiw_owner@h/db",
    )

    assert migration_url == "postgresql+psycopg://aiw_owner:p%40ss%25word@h/db"


@pytest.fixture(autouse=True)
def _restore_settings_cache() -> None:
    """Make sure the lru_cache on get_settings doesn't leak across tests."""
    from app.core.config import get_settings

    yield
    get_settings.cache_clear()
