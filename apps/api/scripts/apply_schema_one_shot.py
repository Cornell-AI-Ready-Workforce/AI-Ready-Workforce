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
_JOB_ATTEMPT_BUILD_INDEXES = {
    "job-attempt-index-number.sql": "uq_job_attempts_tenant_job_number",
    "job-attempt-index-running.sql": "uq_job_attempts_one_running",
}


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
    # These reviewed scripts also run in psql. \g ends the preflight and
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
        if filename.startswith("queue-indexes"):
            # Resolve only the two reviewed psql includes. Concurrent builds
            # require a separate autocommit command after the revision check.
            statement = statement.removeprefix("\\set ON_ERROR_STOP on\n")
            if filename in {"queue-indexes-failures.sql", "queue-indexes-completed.sql"}:
                include, statement = statement.split("\n", 1)
                if include != "\\ir queue-indexes-preflight.sql":
                    raise SchemaOneShotError("queue index build requires the revision preflight")
                preflight = _one_shot_path("queue-indexes-preflight.sql", one_shots_dir=one_shots_dir)
                connection.execute(preflight.read_text(encoding="utf-8"), prepare=False)
            else:
                for guard in ("queue-indexes-preflight.sql", "queue-indexes-drop-check.sql"):
                    include = f"\\ir {guard}\n"
                    if include in statement:
                        path = _one_shot_path(guard, one_shots_dir=one_shots_dir)
                        statement = statement.replace(include, path.read_text(encoding="utf-8"))
        if filename in {
            "queue-indexes-drop-invalid.sql", "queue-indexes-reverse.sql",
            "query-indexes-drop-invalid.sql", "query-indexes-reverse.sql",
            "job-attempt-index-drop-invalid.sql", "job-attempt-rules-reverse.sql",
        }:
            _apply_index_drops(connection, statement)
        elif filename in _JOB_ATTEMPT_BUILD_INDEXES:
            preflight = _one_shot_path("job-attempt-index-preflight.sql", one_shots_dir=one_shots_dir)
            connection.execute(preflight.read_text(encoding="utf-8"), prepare=False)
            connection.execute("SET lock_timeout = '5s'", prepare=False)
            connection.execute("SET statement_timeout = '60s'", prepare=False)
            connection.execute(statement, prepare=False)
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
    try:
        receipt = apply_schema_one_shot(
            database_url=str(args.database_url),
            filename=str(args.filename),
        )
    except psycopg.Error as exc:
        # Database diagnostics can carry stored values. Only the repair's fixed refusal has public counts.
        if args.filename == "job-attempt-duplicates-repair.sql":
            message = f"job-attempt-duplicates-repair: failed SQLSTATE {exc.sqlstate or 'unknown'}"
            if exc.sqlstate == "JAD01" and re.fullmatch(
                re.escape(message) + r" ineligible_groups [0-9]+ ambiguous_groups [0-9]+ groups_left [0-9]+",
                exc.diag.message_primary or "",
            ):
                message = exc.diag.message_primary
            raise SchemaOneShotError(message) from None
        if args.filename in {"job-session-census-read.sql", "job-attempt-duplicates-read.sql"}:
            name = args.filename.removesuffix("-read.sql")
            raise SchemaOneShotError(f"{name}: failed SQLSTATE {exc.sqlstate or 'unknown'}") from None
        if index := _JOB_ATTEMPT_BUILD_INDEXES.get(args.filename):
            message = f"file={args.filename} failed SQLSTATE {exc.sqlstate or 'unknown'} index={index}"
            if (primary := exc.diag.message_primary) is not None:
                message += f": {primary}"
            raise SchemaOneShotError(message) from None
        raise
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
