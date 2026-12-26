"""Serialize schema setup on the shared admin DB; test execution stays parallel."""
from contextlib import contextmanager
import os
import re

from sqlalchemy import create_engine, text


_DB_NAME_PATTERN = r"^aiw_test_[A-Za-z0-9]+_(\d+)_[0-9a-f]{8}$"
# Two-int advisory namespace: AIW / TEST. All workers use the same admin DB.
_BOOTSTRAP_LOCK = {"namespace": 0x414957, "key": 0x54455354}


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