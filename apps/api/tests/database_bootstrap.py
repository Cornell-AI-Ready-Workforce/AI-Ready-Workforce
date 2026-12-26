"""Serialize schema setup on the shared admin DB; test execution stays parallel."""
from contextlib import contextmanager
from logging.config import fileConfig
import os
from pathlib import Path
import re
import secrets

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text


_DB_NAME_PATTERN = r"^aiw_test_[A-Za-z0-9]+_(\d+)_[0-9a-f]{8}$"
# Two-int advisory namespace: AIW / TEST. All workers use the same admin DB.
_BOOTSTRAP_LOCK = {"namespace": 0x414957, "key": 0x54455354}


def migration_config(url: str) -> Config:
    api = Path(__file__).resolve().parents[1]
    cfg = Config(str(api / "alembic.ini"))
    cfg.set_main_option("script_location", str(api / "alembic"))
    cfg.attributes["database_url_override"] = url
    return cfg


def migrate(url: str, revision: str) -> None:
    command.upgrade(migration_config(url), revision)


def admin_engine(url: str):
    return create_engine(url, isolation_level="AUTOCOMMIT", future=True)


@contextmanager
def bootstrap_connection(url: str):
    engine = admin_engine(url)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT pg_advisory_lock(:namespace, :key)"), _BOOTSTRAP_LOCK)
            try:
                yield connection
            finally:
                connection.execute(text("SELECT pg_advisory_unlock(:namespace, :key)"), _BOOTSTRAP_LOCK)
    finally:
        engine.dispose()


def wipe_tables(engine, metadata) -> None:
    """Delete children before parents, in one transaction to preserve foreign-key integrity.

    One round trip carries every delete, because each round trip to a busy server
    costs more than its delete.
    """
    deletes = (str(table.delete().compile(engine)) for table in reversed(metadata.sorted_tables))
    with engine.begin() as connection:
        connection.exec_driver_sql(";".join(deletes))


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def create_migrated_database(connection, database: str, migration, template: str | None) -> None:
    """Migrate once per xdist run. Later workers clone the first worker's empty schema.

    The caller holds the bootstrap lock. The template name carries the controller's
    pid, so reclaim_stale_databases also removes a template that a killed run left.
    A serial run has no template.
    """
    if template and connection.scalar(text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": template}):
        connection.execute(text(f'CREATE DATABASE "{database}" TEMPLATE "{template}"'))
        # A migration also sets up logging (alembic/env.py). Without it, app.main would set this worker to INFO.
        fileConfig(migration_config("").config_file_name, disable_existing_loggers=False)
        return
    connection.execute(text(f'CREATE DATABASE "{database}"'))
    migration()
    if template:
        # Clone after the migration, so a failed migration leaves no template.
        connection.execute(text(f'CREATE DATABASE "{template}" TEMPLATE "{database}"'))


@contextmanager
def migrated_template(admin_url: str, revision: str):
    """An empty database at one revision that other databases clone."""
    # reclaim_stale_databases owns this name shape after a killed run.
    database = f"aiw_test_predecessor_{os.getpid()}_{secrets.token_hex(4)}"
    engine = admin_engine(admin_url)
    url = engine.url.set(database=database).render_as_string(hide_password=False)
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{database}"'))
            try:
                migrate(url, revision)
                yield database
            finally:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
    finally:
        engine.dispose()


def drop_database(admin_url: str, database: str) -> None:
    engine = admin_engine(admin_url)
    try:
        with engine.connect() as connection:
            connection.execute(text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = :db AND pid <> pg_backend_pid()"
            ), {"db": database})
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
    finally:
        engine.dispose()


def drop_run_template(connection, template: str) -> None:
    """The controller holds the bootstrap lock while dropping its own template."""
    connection.execute(text(f'DROP DATABASE IF EXISTS "{template}"'))


def reclaim_stale_databases(connection) -> None:
    """Keep live owners' databases; tolerate another reclaimer winning a drop."""
    rows = connection.execute(
        text("SELECT datname FROM pg_database WHERE datname LIKE 'aiw_test_%'")
    ).scalars()
    for database in rows:
        match = re.match(_DB_NAME_PATTERN, database)
        if match is None or _pid_alive(int(match.group(1))):
            continue
        try:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
        except Exception:  # pragma: no cover - best-effort reclaim.
            pass
