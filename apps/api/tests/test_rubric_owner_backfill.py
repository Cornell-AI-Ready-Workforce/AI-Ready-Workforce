"""rubric-owner-backfill.sql gives each global rubric to the one tenant whose families use it, or changes nothing."""
import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from rubric_backfill_fixtures import API_DIR, Seed, digests, notices, plane
from scripts.apply_schema_one_shot import apply_schema_one_shot

__all__ = ["plane"]
FILE = "rubric-owner-backfill.sql"
NOTICE = "schema-one-shot: NOTICE rubric-owner-backfill: "
ONE_SHOTS = API_DIR.parents[1] / "deploy/aws/one-shots"
RUBRICS = text("SELECT id, owner_tenant_id, CAST(dimensions AS text), CAST(failure_modes AS text), version "
               "FROM rubrics ORDER BY id")


def _rubrics(plane) -> dict[str, tuple]:
    with plane.engine.connect() as conn:
        return {row[0]: tuple(row[1:]) for row in conn.execute(RUBRICS)}


def _forced(plane) -> bool:
    with plane.engine.connect() as conn:
        return conn.scalar(text("SELECT relforcerowsecurity FROM pg_class WHERE oid = 'public.task_families'::regclass"))


def _refused(capsys, plane, match: str) -> list[str]:
    capsys.readouterr()
    with pytest.raises(psycopg.Error, match=match):
        apply_schema_one_shot(database_url=plane.url, filename=FILE)
    return [line for line in capsys.readouterr().out.splitlines() if "rubric-owner-backfill" in line]


def test_backfill_gives_each_global_rubric_to_its_one_family_tenant(capsys, plane):
    with plane.engine.begin() as conn:
        seed = Seed(conn)
        seed.org("tenant_a"), seed.org("tenant_b")
        family_rubric, attempt_rubric, mixed, session_only, unreferenced, job_only = (seed.rubric() for _ in range(6))
        seed.family("tenant_a", family_rubric)
        # Closed jobs in tenant_b do not block; an open job is tenant_b's only use of job_only.
        seed.job("tenant_b", "completed", family_rubric)
        seed.job("tenant_b", "failed_permanent", family_rubric)
        seed.job("tenant_b", "pending", job_only)
        seed.family("tenant_b", seed.rubric("tenant_b"), [attempt_rubric])
        # tenant_b's session and score run name `mixed` too; only tenant_a's family loads it at run time.
        seed.family("tenant_a", mixed)
        other_family = seed.family("tenant_b", seed.rubric("tenant_b"))
        seed.score_run("tenant_b", seed.session("tenant_b", other_family, mixed), mixed)
        seed.session("tenant_b", other_family, session_only)
    before, rubrics_before = digests(plane), _rubrics(plane)
    owners = {family_rubric: "tenant_a", attempt_rubric: "tenant_b", mixed: "tenant_a", job_only: "tenant_b"}

    assert notices(capsys, plane, FILE) == [
        f"rubric-owner-backfill: rubric {rubric} -> {owners[rubric]}" for rubric in sorted(owners)
    ] + ["rubric-owner-backfill: 4 rubrics changed, 2 left global"]
    assert _forced(plane)
    after = digests(plane)
    assert {table for table in before if before[table] != after[table]} == {"rubrics"}
    assert _rubrics(plane) == {rubric: (owners.get(rubric, row[0]), *row[1:])
                               for rubric, row in rubrics_before.items()}
    assert _rubrics(plane)[session_only][0] is None and _rubrics(plane)[unreferenced][0] is None

    assert notices(capsys, plane, FILE) == ["rubric-owner-backfill: 0 rubrics changed, 2 left global; nothing to change"]
    assert digests(plane) == after
    # The guard of the next one-shot now passes on the same data.
    assert "rubric-write-policies: 2 rubrics have owner_tenant_id NULL" in notices(
        capsys, plane, "rubric-write-policies.sql")


def test_backfill_refuses_a_rubric_with_families_in_two_tenants_and_changes_nothing(capsys, plane):
    with plane.engine.begin() as conn:
        seed = Seed(conn)
        seed.org("tenant_a"), seed.org("tenant_b")
        single, shared = seed.rubric(), seed.rubric()
        seed.family("tenant_a", single)
        seed.family("tenant_a", shared)
        seed.family("tenant_b", seed.rubric("tenant_b"), [shared])
    before = digests(plane)

    lines = _refused(capsys, plane, "1 rubrics in several tenants, 0 tenants outside the inventory; nothing changed")

    assert lines == [f"{NOTICE}rubric {shared} has families or open jobs in tenants tenant_a, tenant_b"]
    assert digests(plane) == before
    assert _forced(plane)


@pytest.mark.parametrize("status", ["pending", "running", "retrying"])
def test_backfill_refuses_a_family_in_one_tenant_and_an_open_job_in_another(capsys, plane, status):
    with plane.engine.begin() as conn:
        seed = Seed(conn)
        seed.org("tenant_a"), seed.org("tenant_b")
        rubric = seed.rubric()
        seed.family("tenant_a", rubric)
        seed.job("tenant_b", status, rubric)
    before = digests(plane)

    lines = _refused(capsys, plane, "1 rubrics in several tenants, 0 tenants outside the inventory; nothing changed")

    assert lines == [f"{NOTICE}rubric {rubric} has families or open jobs in tenants tenant_a, tenant_b"]
    assert digests(plane) == before


def test_backfill_refuses_a_family_in_a_tenant_outside_the_inventory(capsys, plane):
    with plane.engine.begin() as conn:
        seed = Seed(conn)
        seed.org("tenant_a")
        rubric, only_x = seed.rubric(), seed.rubric()
        seed.family("tenant_a", rubric)
        # tenant_x has no organizations row and is not the bound migration tenant; it uses two global rubrics.
        seed.family("tenant_x", rubric)
        seed.family("tenant_x", only_x)
    before = digests(plane)

    lines = _refused(capsys, plane, "1 rubrics in several tenants, 1 tenants outside the inventory; nothing changed")

    assert lines == [f"{NOTICE}rubric {rubric} has families or open jobs in tenants tenant_a, tenant_x"] + [
        f"{NOTICE}rubric {r} has families or open jobs in tenant tenant_x, which is not in organizations or the "
        "bound tenant" for r in sorted([rubric, only_x])]
    assert digests(plane) == before
    assert _forced(plane)


def test_backfill_finds_an_open_job_in_a_tenant_that_only_job_dispatch_summary_names(capsys, plane):
    with plane.engine.begin() as conn:
        seed = Seed(conn)
        seed.org("tenant_a")
        rubric = seed.rubric()
        seed.family("tenant_a", rubric)
        seed.job("tenant_y", "pending", rubric)
    before = digests(plane)

    lines = _refused(capsys, plane, "1 rubrics in several tenants, 1 tenants outside the inventory; nothing changed")

    assert lines == [f"{NOTICE}rubric {rubric} has families or open jobs in tenants tenant_a, tenant_y",
                     f"{NOTICE}rubric {rubric} has families or open jobs in tenant tenant_y, which is not in "
                     "organizations or the bound tenant"]
    assert digests(plane) == before


def test_no_job_commits_between_the_job_census_and_the_backfill_commit(plane):
    with plane.engine.begin() as conn:
        seed = Seed(conn)
        seed.org("tenant_a"), seed.org("tenant_b")
        rubric = seed.rubric()
        seed.family("tenant_a", rubric)
    body = (ONE_SHOTS / FILE).read_text().split("BEGIN;\n", 1)[1].rsplit("COMMIT;", 1)[0]

    with plane.engine.connect() as backfill:
        backfill.exec_driver_sql(body)
        # tenant_b submits a generation job that names the rubric while the backfill transaction is open.
        with pytest.raises(OperationalError, match="lock timeout"), plane.engine.begin() as submit:
            submit.exec_driver_sql("SET LOCAL lock_timeout = '1s'")
            Seed(submit).job("tenant_b", "pending", rubric)
        backfill.commit()

    assert _rubrics(plane)[rubric][0] == "tenant_a"


def test_backfill_that_fails_on_a_lock_leaves_task_families_forced(capsys, plane):
    with plane.engine.begin() as conn:
        seed = Seed(conn)
        seed.org("tenant_a")
        rubric = seed.rubric()
        seed.family("tenant_a", rubric)
    before = digests(plane)

    with plane.engine.connect() as holder, holder.begin():
        holder.execute(text("SELECT 1 FROM rubrics WHERE id = :id FOR UPDATE"), {"id": rubric})
        assert _refused(capsys, plane, "lock timeout") == []

    assert digests(plane) == before
    assert _forced(plane)


@pytest.mark.parametrize("version", ["20261110_0001_rubric_writes", "20261102_0001_revision_format"])
def test_backfill_refuses_any_other_alembic_version(capsys, plane, version):
    with plane.engine.begin() as conn:
        seed = Seed(conn)
        seed.org("tenant_a")
        seed.family("tenant_a", seed.rubric())
        conn.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": version})
    before = digests(plane)

    assert _refused(capsys, plane, "alembic_version was not 20261107_0001_thought_heading") == []
    assert digests(plane) == before
    assert _forced(plane)
