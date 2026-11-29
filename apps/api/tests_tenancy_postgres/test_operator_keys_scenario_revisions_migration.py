"""The operator-keys and scenario-revisions one-shot builds the Alembic schema and reverses to its predecessor."""
from functools import partial
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from psycopg.errors import RaiseException
from sqlalchemy import create_engine, make_url, text

from scripts.apply_schema_one_shot import apply_schema_one_shot

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

API_DIR = Path(__file__).resolve().parents[1]
PREDECESSOR = "20261020_0001_submit_source"
TARGET = "20261102_0001_scenario_revs"
ONE_SHOT = "operator-keys-scenario-revisions.sql"
# Catalog facts for the whole public schema, so a change outside the two tables also shows.
SNAPSHOT = {
    "tables": "SELECT relname, relkind, relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner) FROM pg_class "
              "WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p', 'v', 'm', 'S') ORDER BY 1",
    "grants": "SELECT relname, pg_get_userbyid(a.grantor), a.grantee::regrole::text, a.privilege_type, a.is_grantable "
              "FROM pg_class, aclexplode(relacl) AS a WHERE relnamespace = 'public'::regnamespace ORDER BY 1, 2, 3, 4",
    "columns": "SELECT table_name, column_name, ordinal_position, data_type, character_maximum_length, is_nullable, "
               "column_default FROM information_schema.columns WHERE table_schema = 'public' ORDER BY 1, 2",
    "constraints": "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint "
                   "WHERE connamespace = 'public'::regnamespace ORDER BY 1, 2",
    "indexes": "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1, 2",
    "policies": "SELECT tablename, policyname, permissive, roles::text, cmd, qual, with_check FROM pg_policies "
                "WHERE schemaname = 'public' ORDER BY 1, 2",
    "version": "SELECT version_num FROM alembic_version",
}
# Each row makes the reverse refuse, as the Alembic downgrades do.
BLOCKERS = [
    (["INSERT INTO platform_operator_audit_logs (id, actor_subject, action, outcome, request_id, created_at, "
      "prev_hash, entry_hash, api_key_id) VALUES ('keyed', 'ops@example.test', 'operator_api_key_use', 'success', "
      "'request', now(), 'GENESIS', repeat('a', 64), 'key')"],
     "DELETE FROM platform_operator_audit_logs", "platform_operator_audit_logs has rows with api_key_id"),
    # Replica mode skips the family FK: the refusal needs a revision row, not a scenario.
    (["SET LOCAL session_replication_role = replica",
      "INSERT INTO scenario_revisions (id, tenant_id, task_family_id, version, digest, bundle, actor_subject, "
      "created_at) VALUES ('revision', 'tenant', 'family', 1, repeat('a', 64), '{}', 'ops@example.test', now())"],
     "DELETE FROM scenario_revisions", "Refusing to discard populated scenario revision history"),
]


def _alembic(url):
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "alembic"))
    cfg.attributes["database_url_override"] = url
    return cfg


def _execute(url, *statements):
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            for statement in statements:
                conn.execute(text(statement))
    finally:
        engine.dispose()


def _snapshot(url):
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return {name: [tuple(row) for row in conn.execute(text(sql))] for name, sql in SNAPSHOT.items()}
    finally:
        engine.dispose()


def test_one_shot_matches_the_alembic_chain_and_reverses(postgres_admin_url, runtime_role_url, tmp_path):
    script = (API_DIR.parents[1] / "deploy/aws/one-shots" / ONE_SHOT).read_text()
    reverse = script.split("-- Reverse", 1)[1].splitlines()[1:]
    (tmp_path / "reverse.sql").write_text("\n".join(line.removeprefix("-- ") for line in reverse))
    owner = "one_shot_owner_" + uuid4().hex[:12]
    names = {path: f"one_shot_{path}_{uuid4().hex[:12]}" for path in ("alembic", "one_shot")}
    admin_url = make_url(postgres_admin_url)
    superuser = {path: admin_url.set(database=name).render_as_string(hide_password=False) for path, name in names.items()}
    # Alembic and the runner both run as the table owner, as in production: no superuser, no BYPASSRLS.
    as_owner = {path: url + "?options=" + quote(f"-c role={owner}") for path, url in superuser.items()}
    apply = partial(apply_schema_one_shot, database_url=as_owner["one_shot"])
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f"CREATE ROLE {owner} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
            for name in names.values():
                conn.execute(text(f'CREATE DATABASE "{name}" OWNER {owner}'))
        for path in names:
            command.upgrade(_alembic(as_owner[path]), PREDECESSOR)
            # Production default privileges give new tables full DML, so each revoke in the migrations shows.
            _execute(superuser[path], f"ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public "
                     f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {make_url(runtime_role_url).username}")
        predecessor = _snapshot(superuser["one_shot"])
        command.upgrade(_alembic(as_owner["alembic"]), TARGET)
        expected = _snapshot(superuser["alembic"])
        assert expected["version"] == [(TARGET,)]

        _execute(superuser["one_shot"], "UPDATE alembic_version SET version_num = 'unexpected'")
        with pytest.raises(RaiseException, match=f"alembic_version was not {PREDECESSOR}"):
            apply(filename=ONE_SHOT)
        _execute(superuser["one_shot"], f"UPDATE alembic_version SET version_num = '{PREDECESSOR}'")
        assert _snapshot(superuser["one_shot"]) == predecessor
        apply(filename=ONE_SHOT)
        assert _snapshot(superuser["one_shot"]) == expected

        for seed, cleanup, refusal in BLOCKERS:
            _execute(superuser["one_shot"], *seed)
            with pytest.raises(RaiseException, match=refusal):
                apply(filename="reverse.sql", one_shots_dir=tmp_path)
            _execute(superuser["one_shot"], cleanup)
            assert _snapshot(superuser["one_shot"]) == expected
        apply(filename="reverse.sql", one_shots_dir=tmp_path)
        assert _snapshot(superuser["one_shot"]) == predecessor
        command.downgrade(_alembic(as_owner["alembic"]), PREDECESSOR)
        assert _snapshot(superuser["alembic"]) == predecessor
    finally:
        with admin.connect() as conn:
            for name in names.values():
                conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            conn.execute(text(f"DROP ROLE IF EXISTS {owner}"))
        admin.dispose()
