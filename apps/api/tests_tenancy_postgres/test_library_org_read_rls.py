"""The library read binds its tenant without lifting forced row level security."""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine, make_url

from tests.library_org_read_fixtures import LibrarySeed

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]
ONE_SHOT = Path(__file__).resolve().parents[3] / "deploy/aws/one-shots/library-org-read.sql"


def _notices(conn: Connection, body: str) -> list[str]:
    # The owner transaction seeds rows; a savepoint replaces only the file's transaction shell, as in the model test.
    received: list[str] = []

    def handler(diagnostic: psycopg.errors.Diagnostic) -> None:
        assert diagnostic.message_primary is not None
        received.append(diagnostic.message_primary)

    driver = conn.connection.driver_connection
    assert driver is not None
    driver.add_notice_handler(handler)
    try:
        with conn.begin_nested() as savepoint:
            driver.execute(body, prepare=False)
            savepoint.rollback()
    finally:
        driver.remove_notice_handler(handler)
    return received


def test_library_counts_exclude_another_tenant_under_forced_rls(
    owner_engine: Engine, runtime_role_url: str
) -> None:
    runtime_role = make_url(runtime_role_url).username
    library, outside, group = (uuid4().hex for _ in range(3))
    body = ONE_SHOT.read_text().split("BEGIN;\n", 1)[1].rsplit("ROLLBACK;", 1)[0]
    body = body.replace("SET TRANSACTION READ ONLY;\n", "", 1)
    with owner_engine.connect() as conn, conn.begin() as transaction:
        # Other tenancy tests commit a library; hide its flag only until this transaction rolls back.
        previous_libraries = conn.scalars(text("UPDATE organizations SET is_scenario_library = false "
                                              "WHERE is_scenario_library RETURNING id")).all()
        seed = LibrarySeed(conn, library, library=True)
        _, source = seed.participant(group=group, scored_at=True)
        _, open_source = seed.participant("active")
        other = LibrarySeed(conn, outside)
        # A matching group and source in another tenant cannot suppress the library's waiting count.
        other.participant("active", attempt=2, group=group, source=source)
        other.participant("scored", attempt=2, source=open_source)
        other.participant(scored_at=True)
        as_owner = _notices(conn, body)
        before = conn.execute(text("""SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class
            WHERE oid IN ('assessment_runs'::regclass, 'assessment_participants'::regclass, 'sessions'::regclass)
            ORDER BY relname""")).all()
        assert len(before) == 3 and all(enabled and forced for _, enabled, forced in before)
        conn.exec_driver_sql(f'SET LOCAL ROLE "{runtime_role}"')
        assert conn.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one() == (
            False, False)
        conn.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {"tenant": outside})
        # The outside rows exist and are visible before the one-shot switches to the library.
        assert conn.scalar(text("SELECT count(*) FROM assessment_participants")) == 3
        assert conn.scalar(text("SELECT count(*) FROM assessment_participants WHERE tenant_id = :tenant"),
                           {"tenant": library}) == 0
        as_runtime = _notices(conn, body)
        after = conn.execute(text("""SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class
            WHERE oid IN ('assessment_runs'::regclass, 'assessment_participants'::regclass, 'sessions'::regclass)
            ORDER BY relname""")).all()
        assert before == after
        transaction.rollback()

    with owner_engine.connect() as conn:
        assert conn.scalars(text("SELECT id FROM organizations WHERE is_scenario_library")).all() == previous_libraries

    assert as_runtime == as_owner == [
        "library-org-read: library organizations 1",
        "library-org-read: assessment runs 1",
        "library-org-read: non-preview participants 2",
        "library-org-read: non-preview sessions active 1",
        "library-org-read: non-preview sessions scored 1",
        "library-org-read: non-preview sessions submitted 0",
        "library-org-read: non-preview sessions void 0",
        "library-org-read: non-preview sessions other 0",
        "library-org-read: between_tasks_scored 1",
        "library-org-read: between_tasks_open 1",
    ]
