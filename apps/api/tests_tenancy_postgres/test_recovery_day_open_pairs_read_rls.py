from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url

from tests.library_org_read_fixtures import LibrarySeed
from tests.recovery_day_open_pairs_fixtures import FAMILY, FILE, TENANT, RecoverySeed, expected
from tests.recovery_day_sql_scope import scoped_sql
from tests.rubric_backfill_fixtures import Seed
from tests_tenancy_postgres.test_library_org_read_rls import _notices

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_forced_rls_binds_only_the_study_tenant_and_keeps_both_activity_clocks(
    owner_engine: Engine, runtime_role_url: str,
) -> None:
    runtime_role = make_url(runtime_role_url).username
    body = scoped_sql(FILE).split("BEGIN;\n", 1)[1].rsplit("ROLLBACK;", 1)[0]
    body = body.replace("SET TRANSACTION READ ONLY;\n", "", 1)
    with owner_engine.connect() as conn, conn.begin() as transaction:
        seed = RecoverySeed(conn, TENANT)
        conn.execute(text("UPDATE assessment_runs SET status = 'active' WHERE id = :id"), {"id": seed.run_id})
        sources = []
        for status, age, journey_age in (("active", "23 hours", "23 hours 59 minutes 59 seconds"),
                                        ("scored", "1 day", "24 hours"),
                                        ("submitted", "7 days", "24 hours 1 second"),
                                        ("stored-status-seed", "7 days 1 second", "1 hour")):
            participant, source = seed.participant(status)
            sources.append(source)
            conn.execute(text("""UPDATE sessions SET updated_at = now() - CAST(:age AS interval),
                created_at = now() - interval '30 days', instrument_snapshot = jsonb_set(instrument_snapshot::jsonb,
                '{flow_config}', '{"scoring_protocol":"steps_v1"}'::jsonb) WHERE id = :id"""), {"id": source, "age": age})
            conn.execute(text("""UPDATE assessment_participants SET updated_at = now(),
                launched_at = now() - CAST(:age AS interval) WHERE id = :id"""), {"id": participant, "age": journey_age})
        seed.participant("void")
        seed.participant(None, attempt=2, source=sources[1])
        as_owner = _notices(conn, body)
        outside = LibrarySeed(conn, uuid4().hex)
        outside.participant()
        outside.participant("active", attempt=2, source=sources[0])
        seed.family_id = Seed(conn).family(TENANT, seed.rubric_id)
        seed.run_id = seed.run("closed")
        _, source = seed.participant("active")
        seed.participant(None, attempt=2, source=source)
        seed.participant("submitted", attempt=2, source=source)
        assert _notices(conn, body) == as_owner
        security = text("""SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid IN
            ('task_families'::regclass, 'assessment_participants'::regclass, 'sessions'::regclass,
             'assessment_runs'::regclass) ORDER BY relname""")
        before = conn.execute(security).all()
        assert len(before) == 4 and all(enabled and forced for _, enabled, forced in before)
        conn.exec_driver_sql(f'SET LOCAL ROLE "{runtime_role}"')
        assert conn.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one() == (
            False, False)
        conn.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {"tenant": outside.tenant})
        assert conn.scalar(text("SELECT count(*) FROM assessment_participants")) == 2
        assert conn.scalar(text("SELECT count(*) FROM assessment_participants WHERE tenant_id = :tenant"),
                           {"tenant": TENANT}) == 0
        as_runtime = _notices(conn, body)
        assert conn.execute(security).all() == before
        transaction.rollback()
    assert as_runtime == as_owner == expected((0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 3, 4, 2, 1, 2, 1, 1, 0))
    with owner_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM task_families WHERE id = :id"), {"id": FAMILY}) == 0
