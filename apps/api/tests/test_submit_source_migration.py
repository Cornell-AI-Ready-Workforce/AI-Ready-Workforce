import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.session import SessionLocal
from app.services.org_directory import ensure_organization
from app.repositories.runtime import session_repository
from helpers import create_frozen_session


@pytest.mark.parametrize("deployment", ["alembic", "one_shot"])
def test_submit_source_backfill_uses_authoritative_events_and_reverses(client, deployment):
    root = Path(__file__).resolve().parents[3]
    predecessor = "20261018_0004_participant_reads"
    target = "20261020_0001_submit_source"
    spec = importlib.util.spec_from_file_location("submit_source_migration", root / "apps/api/alembic/versions/20261020_0001_submit_source.py")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    script = (root / "deploy/aws/one-shots/submit-source.sql").read_text()
    forward, reverse = script.split("-- Reverse", 1)
    forward = forward.replace("BEGIN;\n", "", 1).removesuffix("\n\n")
    forward = forward.rsplit("COMMIT;", 1)[0]
    reverse_sql = "\n".join(line.removeprefix("-- ") for line in reverse.splitlines()[1:]
                            if line not in {"-- BEGIN;", "-- COMMIT;"})
    expected, events = {}, []
    for tenant_id in ("tenant_a", "tenant_b"):
        ensure_organization(tenant_id)
        template = create_frozen_session(tenant_id=tenant_id)
        expected[str(template.id)] = None
        for status, event_source, trusted, result in (
            ("submitted", None, True, "participant"),
            ("scored", "candidate_submit", True, "participant"),
            ("submitted", "time_expired_freeze", True, "timebox"),
            ("scored", "run_closed_freeze", True, "run_close"),
            ("void", "time_expired_freeze", True, "timebox"),
            ("void", None, True, None),
            ("active", None, True, None),
            ("submitted", "time_expired_freeze", False, "participant"),
        ):
            session = template.model_copy(update={"id": uuid4(), "status": status})
            session_repository.save_session(session)
            expected[str(session.id)] = result
            if event_source:
                events.append(dict(
                    id=str(uuid4()), tenant_id=tenant_id, session_id=str(session.id),
                    event_type="session_submitted", payload={"source": event_source},
                    created_at=datetime.now(timezone.utc), occurred_at=datetime.now(timezone.utc),
                    stream_position=1, schema_version="1.0", actor="system" if trusted else "candidate",
                    producer="session_lifecycle" if trusted else "candidate_client",
                    trust_class="server_authoritative" if trusted else "client_reported",
                    producer_event_id=str(uuid4()),
                ))
    owner = "submit_migration_" + uuid4().hex
    with SessionLocal() as db:
        from app.models.events import EventLogModel

        connection = db.connection()
        expected_index = connection.scalar(text("SELECT indexdef FROM pg_indexes WHERE indexname='ix_sessions_timebox_sweep'"))
        connection.execute(EventLogModel.__table__.insert(), events)
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
        connection.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": predecessor})
        connection.execute(text(f"CREATE ROLE {owner} NOSUPERUSER NOBYPASSRLS"))
        connection.execute(text(f"GRANT USAGE, CREATE ON SCHEMA public TO {owner}"))
        for table in ("sessions", "event_logs"):
            connection.execute(text(f"ALTER TABLE {table} OWNER TO {owner}"))
        connection.execute(text(f"GRANT SELECT ON organizations TO {owner}"))
        connection.execute(text(f"GRANT SELECT, UPDATE ON alembic_version TO {owner}"))
        connection.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))
        connection.execute(text(f"SET LOCAL ROLE {owner}"))
        assert connection.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user")).one() == (False, False)
        assert connection.scalar(text("SELECT count(*) FROM sessions")) == 0
        if deployment == "alembic":
            assert migration.down_revision == predecessor
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
        else:
            with pytest.raises(DBAPIError, match=f"alembic_version was not {predecessor}"), connection.begin_nested():
                connection.execute(text("UPDATE alembic_version SET version_num = 'wrong'"))
                connection.exec_driver_sql(forward)
            connection.exec_driver_sql(forward)
            assert connection.scalar(text("SHOW lock_timeout")) == "5s"
            assert connection.scalar(text("SHOW statement_timeout")) == "1min"
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == target
        assert connection.scalar(text("SELECT count(*) FROM sessions")) == 0
        assert connection.scalar(text("SELECT current_setting('app.current_tenant_id')")) == ""
        assert list(connection.scalars(text("SELECT relforcerowsecurity FROM pg_class WHERE oid IN ('sessions'::regclass, 'event_logs'::regclass)"))) == [True, True]
        connection.execute(text("RESET ROLE"))
        assert dict(connection.execute(text("SELECT id, submit_source FROM sessions")).all()) == expected
        assert connection.scalar(text("SELECT indexdef FROM pg_indexes WHERE indexname='ix_sessions_timebox_sweep'")) == expected_index
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(text("UPDATE sessions SET submit_source = 'unknown'"))
        # Old images can submit between DDL and rollout; replay fills only NULLs.
        replay_id = str(uuid4())
        existing_id = next(key for key, value in expected.items() if value == "timebox")
        connection.execute(text("""INSERT INTO sessions
            (id, tenant_id, task_family_id, candidate_id, status, is_preview, policy,
             config_snapshot, instrument_snapshot, instrument_case_id, instrument_case_title,
             instrument_assessment_format, created_at, updated_at)
            SELECT :id, tenant_id, task_family_id, candidate_id, 'submitted', false, policy,
                   config_snapshot, instrument_snapshot, instrument_case_id, instrument_case_title,
                   instrument_assessment_format, now(), now()
            FROM sessions WHERE id=:template"""), {"id": replay_id, "template": existing_id})
        connection.execute(text("UPDATE sessions SET submit_source='autorevoke' WHERE id=:id"), {"id": existing_id})
        expected.update({replay_id: "participant", existing_id: "autorevoke"})
        connection.execute(text(f"SET LOCAL ROLE {owner}"))
        if deployment == "alembic":
            connection.execute(text(migration.BACKFILL_SQL))
        else:
            replay = (root / "deploy/aws/one-shots/submit-source-replay.sql").read_text()
            replay = replay.replace("BEGIN;\n", "", 1).rsplit("COMMIT;", 1)[0]
            with pytest.raises(DBAPIError, match=f"alembic_version was not {target}"), connection.begin_nested():
                connection.execute(text("UPDATE alembic_version SET version_num = 'wrong'"))
                connection.exec_driver_sql(replay)
            connection.exec_driver_sql(replay)
            assert connection.scalar(text("SHOW lock_timeout")) == "5s"
            assert connection.scalar(text("SHOW statement_timeout")) == "1min"
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == target
        connection.execute(text("RESET ROLE"))
        assert dict(connection.execute(text("SELECT id, submit_source FROM sessions")).all()) == expected
        connection.execute(text(f"SET LOCAL ROLE {owner}"))
        if deployment == "alembic":
            with Operations.context(MigrationContext.configure(connection)):
                migration.downgrade()
        else:
            connection.exec_driver_sql(reverse_sql)
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == predecessor
        assert list(connection.scalars(text("SELECT relforcerowsecurity FROM pg_class WHERE oid IN ('sessions'::regclass, 'event_logs'::regclass)"))) == [True, True]
        assert connection.scalar(text("SELECT count(*) FROM information_schema.columns WHERE table_name='sessions' AND column_name='submit_source'")) == 0
        assert connection.scalar(text("SELECT count(*) FROM pg_indexes WHERE indexname='ix_sessions_timebox_sweep'")) == 0
        connection.execute(text("RESET ROLE"))
        assert connection.scalar(text("SELECT count(*) FROM sessions")) == len(expected)
        db.rollback()
