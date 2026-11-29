"""Provision PostgreSQL diagnostics that require the database owner role."""

from __future__ import annotations

import os

from sqlalchemy import create_engine, text

from app.core.owner_database_url import owner_database_url


def provision(database_url: str) -> None:
    if not database_url.startswith("postgresql"):
        raise RuntimeError("PostgreSQL owner URL is required")

    engine = create_engine(database_url, future=True)
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_stat_statements"))
            installed = connection.execute(
                text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements')")
            ).scalar_one()
            if installed is not True:
                raise RuntimeError("pg_stat_statements extension is not installed")
    finally:
        engine.dispose()


def main() -> int:
    provision(owner_database_url() or os.environ.get("AIW_DATABASE_URL", ""))
    print("postgres-diagnostics: OK extension=pg_stat_statements")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
