"""The rubric write-policy one-shot matches its migration, prints the global rubric count, refuses while a
task family references a global rubric, and reverses."""
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
import psycopg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from scripts.apply_schema_one_shot import apply_schema_one_shot

PREDECESSOR = "20261107_0001_thought_heading"
TARGET = "20261110_0001_rubric_writes"
ONE_SHOT = "rubric-write-policies.sql"
API_DIR = Path(__file__).resolve().parents[1]
POLICIES = text(
    "SELECT policyname, permissive, roles, cmd, qual, with_check FROM pg_policies "
    "WHERE schemaname = 'public' AND tablename = 'rubrics' ORDER BY policyname"
)
ROWS = text("SELECT id, owner_tenant_id, version FROM rubrics ORDER BY id")
NOTICE = "schema-one-shot: NOTICE rubric-write-policies: 2 rubrics have owner_tenant_id NULL\n"
REFUSAL = "2 task families reference one of 2 rubrics with owner_tenant_id NULL; nothing changed"


def _migration():
    path = API_DIR / "alembic/versions/20261110_0001_rubric_writes.py"
    spec = importlib.util.spec_from_file_location("rubric_writes_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _seed(conn) -> str:
    """Two global rubrics, one owned rubric, two organizations, and two tenant_a families on the global rubrics."""
    now = datetime.now(timezone.utc)
    rubric = ("INSERT INTO rubrics (id, owner_tenant_id, dimensions, failure_modes, version) "
              "VALUES (:id, :owner, '[]'::json, '[]'::json, '1.0')")
    global_1, global_2, owned = (str(uuid4()) for _ in range(3))
    for rubric_id, owner_tenant_id in ((global_1, None), (global_2, None), (owned, "tenant_a")):
        conn.execute(text(rubric), {"id": rubric_id, "owner": owner_tenant_id})
    # This test connects as a superuser, which bypasses RLS: tenant_b proves the guard counts each family once.
    for tenant in ("tenant_a", "tenant_b"):
        conn.execute(text("INSERT INTO organizations (id, slug, name, kind, created_at, updated_at) "
                          "VALUES (:id, :id, :id, 'employer', :now, :now)"), {"id": tenant, "now": now})
    case_id = str(uuid4())
    conn.execute(text("""INSERT INTO case_specs (id, tenant_id, title, scenario, artifacts, metrics, allowed_tools,
        simulator_block_ids, simulator_tool_ids, status, version, assessment_format, datasets, parts,
        blueprint_summary, blueprint_validation, created_at, updated_at) VALUES (:id, 'tenant_a', 'Case', 'Scenario',
        '[]'::json, '[]'::json, '[]'::json, '[]'::json, '[]'::json, 'draft', 'v1', 'analysis_simulation', '[]'::json,
        '[]'::json, '{}'::json, '{}'::json, :now, :now)"""), {"id": case_id, "now": now})
    family = """INSERT INTO task_families (id, tenant_id, case_id, variants, rubric_id, status, generation_diagnostics,
        scoring_config, flow_config) VALUES (:id, 'tenant_a', :case_id, '[]'::json, :rubric_id, 'published',
        '{}'::json, '{}'::json, CAST(:flow AS json))"""
    # One family names a global rubric as its rubric, the other names one in an attempt.
    conn.execute(text(family), {"id": str(uuid4()), "case_id": case_id, "rubric_id": global_1, "flow": "{}"})
    conn.execute(text(family), {"id": str(uuid4()), "case_id": case_id, "rubric_id": owned,
                                "flow": '{"attempts": [{"key": "attempt_1", "rubric_id": "%s"}]}' % global_2})
    return owned


def test_rubric_write_policies_one_shot_matches_migration_guards_and_reverses(capsys):
    from app.db.session import engine

    database = "rubric_writes_migration_" + uuid4().hex[:12]
    owner = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "alembic"))
    url = engine.url.set(database=database).render_as_string(hide_password=False)
    cfg.attributes["database_url_override"] = url
    db_engine = create_engine(url)
    script = (API_DIR.parents[1] / "deploy/aws/one-shots" / ONE_SHOT).read_text()
    assert _migration().GUARD_SQL in script

    def state():
        with db_engine.connect() as conn:
            version = conn.scalar(text("SELECT version_num FROM alembic_version"))
            return [tuple(row) for row in conn.execute(POLICIES)], version, conn.execute(ROWS).all()

    try:
        with owner.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{database}"'))
        command.upgrade(cfg, PREDECESSOR)
        with db_engine.begin() as conn:
            owned = _seed(conn)
        before = state()

        capsys.readouterr()
        with pytest.raises(psycopg.Error, match=REFUSAL):
            apply_schema_one_shot(database_url=url, filename=ONE_SHOT)
        assert NOTICE in capsys.readouterr().out
        assert state() == before
        with pytest.raises(DBAPIError, match=REFUSAL):
            command.upgrade(cfg, TARGET)
        assert state() == before

        with db_engine.begin() as conn:
            conn.execute(text("UPDATE task_families SET rubric_id = :owned, flow_config = '{}'::json"), {"owned": owned})
        command.upgrade(cfg, TARGET)
        expected = state()
        assert expected[0] != before[0] and expected[2] == before[2]
        command.downgrade(cfg, PREDECESSOR)
        assert state() == before

        with db_engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = 'unexpected_version'"))
        with pytest.raises(psycopg.Error, match=f"alembic_version was not {PREDECESSOR}"):
            apply_schema_one_shot(database_url=url, filename=ONE_SHOT)
        assert state()[0] == before[0]
        with db_engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": PREDECESSOR})

        capsys.readouterr()
        apply_schema_one_shot(database_url=url, filename=ONE_SHOT)
        assert NOTICE in capsys.readouterr().out
        assert state() == expected
        with pytest.raises(psycopg.Error, match=f"alembic_version was not {PREDECESSOR}"):
            apply_schema_one_shot(database_url=url, filename=ONE_SHOT)

        reverse = script.split("-- Reverse", 1)[1].splitlines()[1:]
        with db_engine.connect() as conn:
            conn.exec_driver_sql("\n".join(line.removeprefix("-- ") for line in reverse))
        assert state() == before
    finally:
        db_engine.dispose()
        with owner.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        owner.dispose()
