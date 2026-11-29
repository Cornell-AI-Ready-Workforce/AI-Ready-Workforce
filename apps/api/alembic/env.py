from __future__ import annotations

from logging.config import fileConfig
import os
import sys

from alembic import context
from sqlalchemy import engine_from_config, pool

CURRENT_DIR = os.path.dirname(__file__)
APP_DIR = os.path.abspath(os.path.join(CURRENT_DIR, ".."))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from app.core.config import get_settings
from app.core.migration_policy import assert_postgres_migration_url
from app.db.base import Base
import app.models.instruments
import app.models.organizations
import app.models.identity
import app.models.sessions
import app.models.events
import app.models.entities
import app.models.model_calls
import app.models.assessments
import app.models.email
import app.models.retention
import app.models.jobs
import app.models.workspace
import app.models.memory  # noqa: F401

config = context.config

settings = get_settings()
# Phase 2A.5: prefer the dedicated owner URL when provided so migrations
# run as the table-owner role, leaving AIW_DATABASE_URL pointing at
# the runtime role. Falls back to database_url for dev convenience.
_migration_url = (
    config.attributes.get("database_url_override")
    or settings.database_owner_url
    or settings.database_url
)
config.set_main_option(
    "sqlalchemy.url",
    assert_postgres_migration_url(_migration_url).replace("%", "%%"),
)

if config.config_file_name is not None:
    # disable_existing_loggers=False so applying the alembic logging config does
    # not silently disable already-configured aiw.* loggers (which breaks
    # caplog assertions in co-collected tests).
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
