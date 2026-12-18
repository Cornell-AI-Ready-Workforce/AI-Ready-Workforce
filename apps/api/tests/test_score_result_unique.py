"""Exercise the production SQL as a table owner subject to row-level security."""
from uuid import UUID, uuid4

from alembic import command
import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import SessionLocal, engine
from scripts.apply_schema_one_shot import apply_schema_one_shot
from test_hot_json_reads import DUPLICATE_IDS, duplicate_result, legacy_duplicate
from test_score_publication_read import PublicationSeed
from tests.job_rollout_fixtures import census_database, migration_owner

PRIOR = "20261217_0001_tryout_keys"
TARGET = "20261218_0001_result_per_run"
UP = "score-result-unique.sql"
DOWN = "score-result-unique-reverse.sql"


def _state(plane):
    with plane.engine.connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        index = conn.scalar(text("SELECT pg_get_indexdef(to_regclass('public.uq_score_results_tenant_run'))"))
        ids = set(conn.scalars(text("SELECT id FROM score_results")))
        return version, index, ids


def test_unique_index_refuses_duplicates_and_matches_alembic_both_ways():
    with census_database(engine.url, PRIOR) as plane:
        with plane.engine.begin() as conn:
            seed = PublicationSeed(conn)
            seed.org("tenant_a")
            seed.scored("tenant_a")
        original = _state(plane)
        result_id, = original[2]
        extra = str(uuid4())
        with Session(plane.engine) as db, db.begin():
            duplicate_result(db, result_id, extra)

        with migration_owner(plane, ["score_results"]) as url:
            with pytest.raises(psycopg.errors.UniqueViolation, match="Multiple score results") as failure:
                apply_schema_one_shot(database_url=url, filename=UP)
            assert failure.value.diag.message_detail is None
            assert _state(plane) == (PRIOR, None, {result_id, extra})
            with pytest.raises(psycopg.errors.RaiseException, match="requires"):
                apply_schema_one_shot(database_url=url, filename=DOWN)
            with plane.engine.begin() as conn:
                conn.execute(text("DELETE FROM score_results WHERE id = :id"), {"id": extra})
            apply_schema_one_shot(database_url=url, filename=UP)
            upgraded = _state(plane)
            assert upgraded == (TARGET, "CREATE UNIQUE INDEX uq_score_results_tenant_run ON "
                                "public.score_results USING btree (tenant_id, score_run_id)", {result_id})
            with pytest.raises(psycopg.errors.RaiseException, match="requires"):
                apply_schema_one_shot(database_url=url, filename=UP)
            apply_schema_one_shot(database_url=url, filename=DOWN)
            assert _state(plane) == original

        command.upgrade(plane.cfg, TARGET)
        assert _state(plane) == upgraded
        command.downgrade(plane.cfg, PRIOR)
        assert _state(plane) == original


def test_one_result_per_run_even_when_inserted_directly(client) -> None:
    from sqlalchemy.exc import IntegrityError
    from test_score_replay import _result_rows, _run_completed_attempt, _seed_submitted_session

    session_id = uuid4()
    _seed_submitted_session(session_id)
    first = _run_completed_attempt(session_id, overall=0.60, position=3)
    with pytest.raises(IntegrityError) as failure, SessionLocal.begin() as db:
        duplicate_result(db, first.id, str(uuid4()))
    assert failure.value.orig.diag.constraint_name == "uq_score_results_tenant_run"
    assert [row.id for row in _result_rows(session_id)] == [str(first.id)]


@pytest.mark.parametrize("duplicate_id", DUPLICATE_IDS)
def test_staff_report_refuses_duplicate_in_either_order(client, request, duplicate_id):
    from app.core.principal_context import PrincipalContext, with_principal
    from app.repositories.sql_store import ScoreServingIntegrityError
    from app.repositories.store import store
    from app.services import assessment_runs_records, employer_read_models
    from test_staff_read_queries import seed_staff_run

    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        _, run = seed_staff_run(1)
        sid = UUID(assessment_runs_records._participant_payloads(run.id, "tenant_a")[0]["session_id"])
        with SessionLocal.begin() as db:
            legacy_duplicate(request, db, store.reports[sid]["score_result"]["id"], duplicate_id)
        with pytest.raises(ScoreServingIntegrityError, match="served_score_ambiguous"):
            employer_read_models._report_facts("tenant_a")
