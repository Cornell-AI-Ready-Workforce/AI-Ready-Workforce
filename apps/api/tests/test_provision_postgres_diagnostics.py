from __future__ import annotations

import pytest

from scripts import provision_postgres_diagnostics as diagnostics


class _Result:
    def scalar_one(self) -> bool:
        return True


class _Connection:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, statement) -> _Result:
        self.statements.append(str(statement))
        return _Result()


class _Begin:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection

    def __enter__(self) -> _Connection:
        return self.connection

    def __exit__(self, *_args) -> None:
        return None


class _Engine:
    def __init__(self) -> None:
        self.connection = _Connection()
        self.disposed = False

    def begin(self) -> _Begin:
        return _Begin(self.connection)

    def dispose(self) -> None:
        self.disposed = True


def test_provision_installs_and_verifies_pg_stat_statements(monkeypatch) -> None:
    engine = _Engine()
    monkeypatch.setattr(diagnostics, "create_engine", lambda *_args, **_kwargs: engine)

    diagnostics.provision("postgresql+psycopg://owner:secret@db/aiw")

    assert any(
        "CREATE EXTENSION IF NOT EXISTS pg_stat_statements" in statement for statement in engine.connection.statements
    )
    assert any("FROM pg_extension" in statement for statement in engine.connection.statements)
    assert engine.disposed is True


def test_provision_rejects_non_postgres_url() -> None:
    with pytest.raises(RuntimeError, match="PostgreSQL owner URL is required"):
        diagnostics.provision("sqlite+pysqlite:///aiw.db")
