from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import psycopg

from app.core.migration_policy import assert_postgres_migration_url
from app.core.owner_database_url import owner_database_url


ROOT_DIR = Path(__file__).resolve().parents[3]
ONE_SHOTS_DIR = ROOT_DIR / "deploy" / "aws" / "one-shots"
_FILENAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.sql$")


class SchemaOneShotError(RuntimeError):
    pass


class _Result(Protocol):
    def fetchall(self) -> list[tuple]: ...


class _Connection(Protocol):
    def __enter__(self) -> "_Connection": ...

    def __exit__(self, exc_type, exc, traceback) -> bool | None: ...

    def execute(self, statement: str, *, prepare: bool) -> _Result: ...

    def add_notice_handler(self, callback: Callable[[psycopg.errors.Diagnostic], None]) -> None: ...


@dataclass(frozen=True)
class SchemaOneShotReceipt:
    filename: str
    sha256: str


def _psycopg_url(database_url: str) -> str:
    validated = assert_postgres_migration_url(database_url)
    if validated.startswith("postgresql+psycopg://"):
        return "postgresql://" + validated.removeprefix("postgresql+psycopg://")
    if validated.startswith("postgres://"):
        return "postgresql://" + validated.removeprefix("postgres://")
    return validated


def _one_shot_path(filename: str, *, one_shots_dir: Path) -> Path:
    if not _FILENAME_RE.fullmatch(filename):
        raise SchemaOneShotError(
            "schema one-shot must be a bare lowercase SQL filename"
        )
    directory = one_shots_dir.resolve()
    path = directory / filename
    if not path.is_file():
        raise SchemaOneShotError(f"schema one-shot does not exist: {filename}")
    if path.resolve().parent != directory:
        raise SchemaOneShotError("schema one-shot must remain inside its directory")
    return path


def _print_notice(diagnostic: psycopg.errors.Diagnostic) -> None:
    print(f"schema-one-shot: NOTICE {diagnostic.message_primary}")


def _apply_index_drops(connection: _Connection, statement: str) -> None:
    # These two reviewed scripts also run in psql. \g ends the preflight and
    # \gexec dispatches each selected DROP independently on the autocommit connection.
    # psql needs ON_ERROR_STOP. psycopg already raises on the first failed statement.
    statement = statement.removeprefix("\\set ON_ERROR_STOP on\n")
    guard, remaining = statement.split("\n\\g\n")
    query, finish = remaining.split("\n\\gexec\n")
    connection.execute(guard, prepare=False)
    for (drop,) in connection.execute(query, prepare=False).fetchall():
        print(f"schema-one-shot: {drop}")
        connection.execute(drop, prepare=False)
    if finish.strip():
        connection.execute(finish, prepare=False)


def apply_schema_one_shot(
    *,
    database_url: str,
    filename: str,
    one_shots_dir: Path = ONE_SHOTS_DIR,
    connect: Callable[..., _Connection] = psycopg.connect,
) -> SchemaOneShotReceipt:
    path = _one_shot_path(filename, one_shots_dir=one_shots_dir)
    sql_bytes = path.read_bytes()
    if not sql_bytes.strip():
        raise SchemaOneShotError("schema one-shot must not be empty")
    try:
        statement = sql_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SchemaOneShotError("schema one-shot must be UTF-8") from exc

    # Each file opens and commits its own transactions; a CREATE INDEX CONCURRENTLY file runs outside one.
    with connect(_psycopg_url(database_url), autocommit=True) as connection:
        # A reviewed file reports counts through RAISE NOTICE; the task log shows them.
        connection.add_notice_handler(_print_notice)
        if filename in {"query-indexes-drop-invalid.sql", "query-indexes-reverse.sql"}:
            _apply_index_drops(connection, statement)
        else:
            connection.execute(statement, prepare=False)

    return SchemaOneShotReceipt(
        filename=filename,
        sha256=hashlib.sha256(sql_bytes).hexdigest(),
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Apply one reviewed AIW PostgreSQL schema cutover."
    )
    parser.add_argument("filename")
    parser.add_argument(
        "--database-url",
        default=owner_database_url() or os.getenv("AIW_DATABASE_URL", ""),
    )
    args = parser.parse_args()
    receipt = apply_schema_one_shot(
        database_url=str(args.database_url),
        filename=str(args.filename),
    )
    print(
        "schema-one-shot: OK "
        f"file={receipt.filename} sha256={receipt.sha256}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"schema-one-shot: FAIL ({exc})", file=sys.stderr)
        raise SystemExit(1)
