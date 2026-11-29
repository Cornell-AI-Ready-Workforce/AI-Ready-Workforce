#!/usr/bin/env python
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from app.core.owner_database_url import owner_database_url

ROOT_DIR = Path(__file__).resolve().parents[3]
API_DIR = ROOT_DIR / "apps" / "api"


def load_local_runtime_env() -> Path | None:
    """Load the same local env file used by dev/demo stack scripts."""
    for path in (API_DIR / ".env.local", API_DIR / ".env"):
        if not path.exists():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if not key:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            os.environ.setdefault(key, value)
        return path
    return None


@dataclass(frozen=True)
class MigrationHeadStatus:
    expected_heads: list[str]
    database_versions: list[str]
    current: bool
    reason: str


def migration_head_status(expected_heads: set[str], database_versions: set[str]) -> MigrationHeadStatus:
    expected = sorted(expected_heads)
    actual = sorted(database_versions)
    if not expected:
        return MigrationHeadStatus(expected, actual, False, "repo_has_no_alembic_heads")
    if not actual:
        return MigrationHeadStatus(expected, actual, False, "database_has_no_alembic_version")
    if actual != expected:
        return MigrationHeadStatus(expected, actual, False, "database_not_at_repo_head")
    return MigrationHeadStatus(expected, actual, True, "database_at_repo_head")


def repo_heads() -> set[str]:
    config = Config(str(API_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(API_DIR / "alembic"))
    return set(ScriptDirectory.from_config(config).get_heads())


def _database_url() -> str:
    url = owner_database_url() or os.getenv("AIW_DATABASE_URL")
    if not url:
        raise RuntimeError("AIW_DATABASE_OWNER_URL or AIW_DATABASE_URL must be set")
    return url


def database_versions() -> set[str]:
    database_url = _database_url()
    engine = create_engine(database_url, pool_pre_ping=True)
    try:
        try:
            with engine.connect() as connection:
                rows = connection.execute(text("select version_num from alembic_version")).scalars().all()
        except SQLAlchemyError as exc:
            detail = str(getattr(exc, "orig", None) or exc)
            detail = detail.replace(database_url, "[redacted-url]")
            for password in (make_url(database_url).password, os.getenv("AIW_DATABASE_OWNER_PASSWORD")):
                if password:
                    for value in (quote(password, safe=""), password):
                        detail = detail.replace(value, "[redacted]")
            # libpq escapes quotes and whitespace with backslashes; redact whole connection values.
            quoted_value = r"'(?:\\.|[^'\\])*'" + r'|"(?:\\.|[^"\\])*"'
            url_start = r"[a-zA-Z][a-zA-Z0-9+.-]*://"
            connection_start = rf"(?:[A-Za-z_]\w*\s*=|{url_start})"
            # A wrapper can quote the entire DSN and escape its values a second time.
            detail = re.sub(
                rf"(?=['\"]\s*{connection_start})(?:{quoted_value})",
                "[redacted-connection]", detail, flags=re.DOTALL,
            )
            detail = re.sub(
                rf"\b[A-Za-z_]\w*\s*=\s*(?:{quoted_value}|(?:\\.|[^\s\\])+)",
                "[redacted-conninfo]", detail, flags=re.DOTALL,
            )
            detail = re.sub(
                rf"""{url_start}(?:\\.|[^\s'"\\])+""",
                "[redacted-url]", detail, flags=re.DOTALL,
            )
            detail = " ".join(detail.splitlines())
            raise RuntimeError(f"could_not_read_alembic_version:{exc.__class__.__name__}: {detail}") from exc
    finally:
        engine.dispose()
    return {str(row) for row in rows if str(row).strip()}


def main() -> int:
    load_local_runtime_env()
    try:
        status = migration_head_status(repo_heads(), database_versions())
    except RuntimeError as exc:
        print(f"migration-head: FAIL reason={exc}", file=sys.stderr)
        return 1
    if status.current:
        print(f"migration-head: OK {','.join(status.expected_heads)}")
        return 0
    print(
        "migration-head: FAIL "
        f"reason={status.reason} "
        f"expected={status.expected_heads} "
        f"database={status.database_versions}",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
