from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from scripts.apply_schema_one_shot import (
    SchemaOneShotError,
    apply_schema_one_shot,
)


class _Connection:
    def __init__(self) -> None:
        self.executed: list[tuple[str, bool]] = []
        self.notice_handlers: list = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        return False

    def execute(self, statement: str, *, prepare: bool) -> None:
        self.executed.append((statement, prepare))

    def add_notice_handler(self, callback) -> None:
        self.notice_handlers.append(callback)


def test_apply_schema_one_shot_executes_exact_bare_file_once(tmp_path: Path) -> None:
    sql = "BEGIN; SELECT 1; COMMIT;\n"
    (tmp_path / "schema-cutover.sql").write_text(sql, encoding="utf-8")
    connection = _Connection()
    connected: list[tuple[str, dict]] = []

    receipt = apply_schema_one_shot(
        database_url="postgresql+psycopg://owner:secret@db/aiw",
        filename="schema-cutover.sql",
        one_shots_dir=tmp_path,
        connect=lambda url, **options: connected.append((url, options)) or connection,
    )

    assert connected == [("postgresql://owner:secret@db/aiw", {"autocommit": True})]
    assert connection.executed == [(sql, False)]
    assert len(connection.notice_handlers) == 1
    assert receipt.filename == "schema-cutover.sql"
    assert receipt.sha256 == hashlib.sha256(sql.encode()).hexdigest()


@pytest.mark.parametrize(
    "filename",
    ["../schema.sql", "nested/schema.sql", "/tmp/schema.sql", "schema.txt"],
)
def test_apply_schema_one_shot_rejects_non_bare_sql_filename(
    tmp_path: Path,
    filename: str,
) -> None:
    with pytest.raises(SchemaOneShotError, match="bare lowercase SQL filename"):
        apply_schema_one_shot(
            database_url="postgresql://owner:secret@db/aiw",
            filename=filename,
            one_shots_dir=tmp_path,
            connect=lambda _url, **_options: _Connection(),
        )


def test_apply_schema_one_shot_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(SchemaOneShotError, match="does not exist"):
        apply_schema_one_shot(
            database_url="postgresql://owner:secret@db/aiw",
            filename="missing.sql",
            one_shots_dir=tmp_path,
            connect=lambda _url, **_options: _Connection(),
        )


@pytest.mark.parametrize("index", ["failures", "completed"])
def test_queue_build_checks_revision_in_separate_command(index):
    connection = _Connection()
    apply_schema_one_shot(
        database_url="postgresql://owner:secret@db/aiw",
        filename=f"queue-indexes-{index}.sql",
        connect=lambda *_args, **_options: connection,
    )
    guard, build = (sql for sql, _ in connection.executed)
    assert "20261218_0001_result_per_run" in guard and "alembic_version" in guard
    assert build.startswith(f"CREATE INDEX CONCURRENTLY ix_job_runs_queue_{index}")
