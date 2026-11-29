"""A fresh database at 20261107_0001_thought_heading and seed rows for the rubric owner one-shots."""
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, text

from scripts.apply_schema_one_shot import ONE_SHOTS_DIR, apply_schema_one_shot

PREDECESSOR = "20261107_0001_thought_heading"
API_DIR = Path(__file__).resolve().parents[1]
NOTICE = "schema-one-shot: NOTICE "


@pytest.fixture()
def plane():
    from app.db.session import engine

    database = "rubric_backfill_" + uuid4().hex[:12]
    admin = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    url = engine.url.set(database=database).render_as_string(hide_password=False)
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "alembic"))
    cfg.attributes["database_url_override"] = url
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{database}"'))
    db_engine = create_engine(url)
    try:
        command.upgrade(cfg, PREDECESSOR)
        yield SimpleNamespace(url=url, cfg=cfg, engine=db_engine)
    finally:
        db_engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        admin.dispose()


def notices(capsys, plane, filename: str, *, one_shots_dir=ONE_SHOTS_DIR) -> list[str]:
    """Apply one file with the release runner and return its NOTICE lines."""
    capsys.readouterr()
    apply_schema_one_shot(database_url=plane.url, filename=filename, one_shots_dir=one_shots_dir)
    return [line.removeprefix(NOTICE) for line in capsys.readouterr().out.splitlines() if line.startswith(NOTICE)]


def digests(plane) -> dict[str, str]:
    """One digest of every row of every public table."""
    with plane.engine.connect() as conn:
        tables = conn.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")).all()
        return {table: conn.scalar(text(
            f"SELECT md5(COALESCE(string_agg(CAST(t AS text), '|' ORDER BY CAST(t AS text)), '')) FROM public.\"{table}\" AS t"
        )) for table in tables}


class Seed:
    """Raw inserts as the superuser test role, which RLS does not bind."""

    def __init__(self, conn):
        self.conn = conn
        self.now = datetime.now(timezone.utc)

    def _id(self) -> str:
        return str(uuid4())

    def org(self, tenant: str) -> str:
        self.conn.execute(text("INSERT INTO organizations (id, slug, name, kind, created_at, updated_at) "
                               "VALUES (:id, :id, :id, 'employer', :now, :now)"), {"id": tenant, "now": self.now})
        return tenant

    def rubric(self, owner: str | None = None) -> str:
        rubric_id = self._id()
        self.conn.execute(text("INSERT INTO rubrics (id, owner_tenant_id, dimensions, failure_modes, version) "
                               "VALUES (:id, :owner, '[{\"key\": \"d\"}]'::json, '[\"f\"]'::json, '1.0')"),
                          {"id": rubric_id, "owner": owner})
        return rubric_id

    def family(self, tenant: str, rubric_id: str, attempt_rubric_ids=(), status="published") -> str:
        case_id, family_id = self._id(), self._id()
        self.conn.execute(text("""INSERT INTO case_specs (id, tenant_id, title, scenario, artifacts, metrics,
            allowed_tools, simulator_block_ids, simulator_tool_ids, status, version, assessment_format, datasets, parts,
            blueprint_summary, blueprint_validation, created_at, updated_at) VALUES (:id, :tenant, 'Case', 'Scenario',
            '[]'::json, '[]'::json, '[]'::json, '[]'::json, '[]'::json, 'draft', 'v1', 'analysis_simulation', '[]'::json,
            '[]'::json, '{}'::json, '{}'::json, :now, :now)"""), {"id": case_id, "tenant": tenant, "now": self.now})
        attempts = [{"key": f"attempt_{i}", "rubric_id": rid} for i, rid in enumerate(attempt_rubric_ids, 1)]
        self.conn.execute(text("""INSERT INTO task_families (id, tenant_id, case_id, variants, rubric_id, status,
            template_lifecycle_status, generation_diagnostics, scoring_config, flow_config) VALUES (:id, :tenant,
            :case_id, '[]'::json, :rubric_id, :status, 'active', '{}'::json, '{}'::json, CAST(:flow AS json))"""),
            {"id": family_id, "tenant": tenant, "case_id": case_id, "rubric_id": rubric_id, "status": status,
             "flow": json.dumps({"attempts": attempts})})
        return family_id

    def session(self, tenant: str, family_id: str, rubric_id: str) -> str:
        session_id, case = self._id(), {"id": self._id(), "title": "Seed", "assessment_format": "analysis_simulation"}
        self.conn.execute(text("""INSERT INTO sessions (id, tenant_id, task_family_id, candidate_id, status,
            instrument_snapshot, instrument_case_id, instrument_case_title, instrument_assessment_format, policy,
            config_snapshot, created_at, updated_at) VALUES (:id, :tenant, :family, 'cand', 'completed',
            CAST(:snapshot AS json), :case_id, 'Seed', 'analysis_simulation', '{}'::json, '{}'::json, :now, :now)"""),
            {"id": session_id, "tenant": tenant, "family": family_id, "case_id": case["id"], "now": self.now,
             "snapshot": json.dumps({"case": case, "rubric": {"id": rubric_id, "owner_tenant_id": None}})})
        return session_id

    def score_run(self, tenant: str, session_id: str, rubric_id: str) -> None:
        self.conn.execute(text("""INSERT INTO score_runs (id, tenant_id, session_id, scorer_version, rubric_record_id,
            rubric_version, created_at) VALUES (:id, :tenant, :session, 's1', :rubric, '1.0', :now)"""),
            {"id": self._id(), "tenant": tenant, "session": session_id, "rubric": rubric_id, "now": self.now})

    def memory_entry(self, tenant: str, rubric_id: str) -> str:
        entry_id = self._id()
        self.conn.execute(text("""INSERT INTO memory_entries (id, tenant_id, layer, source_entity_type, source_entity_id,
            source_type, status, visibility_scope, text_content, metadata_json, created_at, updated_at) VALUES (:id,
            :tenant, 'content', 'rubric', :rubric, 'system', 'active', '[]'::json, 'x', '{}'::json, :now, :now)"""),
            {"id": entry_id, "tenant": tenant, "rubric": rubric_id, "now": self.now})
        return entry_id

    def memory_chunk(self, tenant: str, entry_id: str, rubric_id: str) -> None:
        self.conn.execute(text("""INSERT INTO memory_chunks (id, memory_entry_id, tenant_id, chunk_index, text_content,
            metadata_json, fts_document, embedding, updated_at) VALUES (:id, :entry, :tenant, 0, 'x',
            CAST(:metadata AS json), 'x', '[]'::json, :now)"""), {"id": self._id(), "entry": entry_id,
            "tenant": tenant, "metadata": json.dumps({"source_entity_id": rubric_id}), "now": self.now})

    def job(self, tenant: str, status: str, rubric_id: str, *, in_result: bool = False) -> None:
        """A generation job whose request (or result) names the rubric as a swapped attempt rubric."""
        flow = json.dumps({"flow_config": {"attempts": [{"key": "attempt_1", "rubric_id": rubric_id}]}})
        self.conn.execute(text("""INSERT INTO job_runs (id, tenant_id, created_by, job_type, target_type, target_id,
            status, request_payload, result_payload, created_at, updated_at) VALUES (:id, :tenant, 'staff', 'generate',
            'case', 'c', :status, CAST(:request AS json), CAST(:result AS json), :now, :now)"""),
            {"id": self._id(), "tenant": tenant, "status": status, "now": self.now,
             "request": "{}" if in_result else flow, "result": flow if in_result else None})

    def public_profile(self, tenant: str) -> None:
        self.conn.execute(text("INSERT INTO tenant_public_profiles (tenant_id, branding, updated_at) "
                               "VALUES (:tenant, '{}'::json, :now)"), {"tenant": tenant, "now": self.now})

    def revision(self, tenant: str, family_id: str, rubric_id: str) -> None:
        self.conn.execute(text("""INSERT INTO scenario_revisions (id, tenant_id, task_family_id, version, digest, bundle,
            actor_subject, created_at) VALUES (:id, :tenant, :family, 1, 'd', :bundle, 'operator', :now)"""),
            {"id": self._id(), "tenant": tenant, "family": family_id, "now": self.now,
             "bundle": json.dumps({"rubric_id": rubric_id})})

    def analytics(self, rubric_id: str) -> None:
        self.conn.execute(text("""INSERT INTO analytics_score_completions (id, cohort_id, scorer_version,
            rubric_record_id, rubric_version, rubric_owner_kind, needs_human_review, completed_at) VALUES (:id, 'c',
            's1', :rubric, '1.0', 'global', false, :now)"""), {"id": self._id(), "rubric": rubric_id, "now": self.now})
