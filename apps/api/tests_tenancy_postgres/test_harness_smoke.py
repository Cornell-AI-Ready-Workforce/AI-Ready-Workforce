"""Postgres tenancy harness smoke tests.

These prove the runway is in place for Phase 1.5 (RLS) without yet enabling
RLS itself. The fixtures live in ``conftest.py``; each test exercises one of
the harness checkpoints the user asked for:

1. ``test_alembic_migrates_from_empty`` — Alembic applies cleanly to a fresh
   database; the schema contains the expected tenant-owned tables.
2. ``test_runtime_role_has_dml_no_ddl`` — the ``aiw_app_test`` role can
   read/write but cannot create tables, mirroring the privilege shape Phase
   1.5 will apply to the production ``aiw_app`` role.
3. ``test_set_config_round_trips_inside_transaction`` — the request-scoped
   ``set_config('app.current_tenant_id', ..., true)`` plumbing that 1.5's
   RLS policies will read works as expected.
4. ``test_set_config_does_not_persist_across_transactions`` — sanity check
   that ``SET LOCAL`` semantics hold via ``set_config(..., true)``.
"""

from __future__ import annotations

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ProgrammingError


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_alembic_migrates_from_empty(owner_engine: Engine) -> None:
    inspector = inspect(owner_engine)
    tables = set(inspector.get_table_names())
    # A representative selection of tenant-owned tables that should exist
    # after migrations apply. Update only when the schema changes deliberately.
    expected_subset = {
        "organizations",
        "users",
        "memberships",
        "case_specs",
        "sessions",
        "audit_logs",
        "job_runs",
        "admin_policies",
    }
    missing = expected_subset - tables
    assert not missing, f"Migrations did not produce expected tables: {missing}"


def test_alembic_head_omits_retired_tables(owner_engine: Engine) -> None:
    tables = set(inspect(owner_engine).get_table_names())
    retired_tables = {
        "pilot_runs",
        "pilot_run_participants",
        "pilot_session_feedback",
        "pilot_stakeholder_feedback",
        "dashboard_states",
        "session_notebooks",
        "session_python_history",
        "session_sql_history",
    }

    assert retired_tables.isdisjoint(tables)


def test_phase_1_2_expand_added_tenant_id_to_operational_tables(owner_engine: Engine) -> None:
    """Phase 1.2 expand: every previously-pending operational table now carries tenant_id.

    The column is nullable in the expand phase; Phase 1.4's contract migration
    flips it to NOT NULL. This test only verifies the column exists with an
    index — the contract assertions land alongside that migration.
    """
    inspector = inspect(owner_engine)
    expanded_tables = [
        "event_logs",
        "score_results",
        "reports",
        "export_runs",
        "deliverables",
        "oral_responses",
        "task_families",
        "case_datasets",
        "job_attempts",
    ]
    for table in expanded_tables:
        columns = {col["name"] for col in inspector.get_columns(table)}
        assert "tenant_id" in columns, f"{table} is missing tenant_id after expand migration"
        indexed_columns = {
            tuple(idx["column_names"]) for idx in inspector.get_indexes(table)
        }
        assert ("tenant_id",) in indexed_columns, (
            f"{table}.tenant_id is not indexed after expand migration"
        )


def test_runtime_role_has_dml_no_ddl(runtime_engine: Engine) -> None:
    # DML reads work — pick a globally-shared table that exists from the start.
    with runtime_engine.connect() as conn:
        rows = conn.execute(text("SELECT count(*) FROM organizations")).scalar()
        assert rows is not None  # the count is fine either way; the call must succeed

    # DDL must be refused; insufficient_privilege confirms we are not the owner.
    with runtime_engine.connect() as conn, pytest.raises(ProgrammingError):
        conn.execute(text("CREATE TABLE tenancy_smoke_should_fail (id int)"))
        conn.commit()


def test_set_config_round_trips_inside_transaction(runtime_engine: Engine) -> None:
    """The exact pattern Phase 1.5's request-scoped session will use."""
    with runtime_engine.connect() as conn:
        with conn.begin():
            conn.execute(
                text("SELECT set_config('app.current_tenant_id', :v, true)"),
                {"v": "tenant_alpha"},
            )
            value = conn.execute(
                text("SELECT current_setting('app.current_tenant_id', true)")
            ).scalar()
            assert value == "tenant_alpha"


def test_set_config_does_not_persist_across_transactions(runtime_engine: Engine) -> None:
    """``set_config(..., true)`` is transaction-scoped — required by RLS design."""
    with runtime_engine.connect() as conn:
        with conn.begin():
            conn.execute(
                text("SELECT set_config('app.current_tenant_id', :v, true)"),
                {"v": "tenant_alpha"},
            )

        # New transaction; the LOCAL setting must not leak across.
        with conn.begin():
            value = conn.execute(
                text("SELECT current_setting('app.current_tenant_id', true)")
            ).scalar()
            # current_setting with missing_ok=true returns '' (empty string), not NULL.
            assert value in ("", None), (
                f"Expected app.current_tenant_id to reset between transactions; "
                f"got {value!r}"
            )


def test_missing_setting_returns_empty_string_not_error(runtime_engine: Engine) -> None:
    """``current_setting(..., true)`` is the form Phase 1.5 RLS policies use.

    With ``missing_ok=true`` the call returns an empty string instead of
    raising when the GUC is unset — the predicate
    ``nullif(current_setting('app.current_tenant_id', true), '')`` then yields
    NULL, which forces an unset tenant to fail RLS rather than match
    everything.
    """
    with runtime_engine.connect() as conn, conn.begin():
        value = conn.execute(
            text("SELECT current_setting('app.unset_namespace_smoke', true)")
        ).scalar()
        assert value in ("", None)
