"""Both deployment paths replace the role contract and convert existing rows."""
import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.session import SessionLocal
from helpers import create_frozen_session


@pytest.mark.parametrize("deployment", ["alembic", "one_shot"])
def test_assistant_role_migration_converts_rows_and_replaces_check(client, deployment):
    root = Path(__file__).resolve().parents[3]
    session = create_frozen_session()
    owner = "feedback_migration_" + uuid4().hex
    spec = importlib.util.spec_from_file_location("feedback_role_migration", root / "apps/api/alembic/versions/20261004_0002_feedback_assistant.py")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with SessionLocal() as db:
        connection = db.connection()
        connection.execute(text("ALTER TABLE feedback_chat_messages DROP CONSTRAINT ck_feedback_chat_role"))
        connection.execute(text("ALTER TABLE feedback_chat_messages ADD CONSTRAINT ck_feedback_chat_role CHECK (role IN ('candidate', 'coach'))"))
        connection.execute(text("INSERT INTO feedback_chat_messages (id, tenant_id, session_id, role, text, created_at, status) VALUES (:id, 'tenant_a', :session, 'coach', '', now(), 'delivered')"),
                           {"id": uuid4().hex, "session": str(session.id)})
        connection.execute(text(f"CREATE ROLE {owner} NOSUPERUSER NOBYPASSRLS"))
        connection.execute(text(f"GRANT USAGE, CREATE ON SCHEMA public TO {owner}"))
        connection.execute(text(f"ALTER TABLE feedback_chat_messages OWNER TO {owner}"))
        connection.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))
        connection.execute(text("UPDATE alembic_version SET version_num = '20261004_0001_workspace_restore'"))
        connection.execute(text(f"GRANT SELECT, UPDATE ON alembic_version TO {owner}"))
        connection.execute(text(f"SET LOCAL ROLE {owner}"))
        assert connection.scalar(text("SELECT count(*) FROM feedback_chat_messages")) == 0
        if deployment == "alembic":
            assert migration.down_revision == "20261004_0001_workspace_restore"
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
        else:
            script = (root / "deploy/aws/one-shots/feedback-assistant-role.sql").read_text()
            forward, reverse = script.split("\nCOMMIT;", 1)
            assert "\nBEGIN;\n" in forward
            assert reverse.strip().startswith("-- BEGIN;") and reverse.strip().endswith("-- COMMIT;")
            # Keep both directions in the test transaction so the role and DDL roll back.
            connection.execute(text(forward.replace("\nBEGIN;\n", "\n")))
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "20261004_0002_feedback_assistant"
        assert connection.scalar(text("SELECT relforcerowsecurity FROM pg_class WHERE oid='feedback_chat_messages'::regclass")) is True
        connection.execute(text("RESET ROLE"))
        assert list(connection.scalars(text("SELECT role FROM feedback_chat_messages"))) == ["assistant"]
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(text("UPDATE feedback_chat_messages SET role='coach'"))
        connection.execute(text(f"SET LOCAL ROLE {owner}"))
        if deployment == "alembic":
            with Operations.context(MigrationContext.configure(connection)):
                migration.downgrade()
        else:
            reverse_sql = "\n".join(line.removeprefix("-- ") for line in reverse.strip().splitlines()
                                    if line not in {"-- BEGIN;", "-- COMMIT;"})
            connection.execute(text(reverse_sql))
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "20261004_0001_workspace_restore"
        assert connection.scalar(text("SELECT relforcerowsecurity FROM pg_class WHERE oid='feedback_chat_messages'::regclass")) is True
        connection.execute(text("RESET ROLE"))
        assert list(connection.scalars(text("SELECT role FROM feedback_chat_messages"))) == ["coach"]
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(text("UPDATE feedback_chat_messages SET role='assistant'"))
        db.rollback()


def test_feedback_migration_head_matches_database(capsys, monkeypatch):
    from scripts import check_migration_head
    monkeypatch.setattr(check_migration_head, "load_local_runtime_env", lambda: None)
    monkeypatch.delenv("AIW_DATABASE_OWNER_URL", raising=False)
    assert check_migration_head.main() == 0
    heads = ','.join(sorted(check_migration_head.repo_heads()))
    assert f"migration-head: OK {heads}" in capsys.readouterr().out
