"""Fail closed unless the migration target has no user-created tables."""

from __future__ import annotations

import os
import sys

from sqlalchemy import create_engine, text

from app.core.owner_database_url import owner_database_url


def assert_no_user_tables(rows: list[tuple[str, str]]) -> None:
    if not rows:
        return
    tables = ", ".join(f"{schema}.{table}" for schema, table in rows)
    raise RuntimeError(f"fresh_database_required: existing user tables: {tables}")


def assert_fresh_database(database_url: str) -> None:
    if not database_url.startswith("postgresql"):
        raise RuntimeError("PostgreSQL owner URL is required")

    engine = create_engine(database_url, future=True)
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    """
                    SELECT table_schema, table_name
                    FROM information_schema.tables
                    WHERE table_type = 'BASE TABLE'
                      AND table_schema NOT IN ('information_schema', 'pg_catalog')
                      AND table_schema NOT LIKE 'pg_toast%'
                    ORDER BY table_schema, table_name
                    """
                )
            ).all()
        assert_no_user_tables([(str(schema), str(table)) for schema, table in rows])
    finally:
        engine.dispose()


def main() -> int:
    assert_fresh_database(owner_database_url() or os.environ.get("AIW_DATABASE_URL", ""))
    print("fresh-database: OK user_tables=0")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"fresh-database: FAIL ({exc})", file=sys.stderr)
        raise SystemExit(1)
