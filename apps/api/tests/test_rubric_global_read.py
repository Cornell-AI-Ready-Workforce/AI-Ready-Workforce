"""rubric-global-read.sql lists every reference to each global rubric per tenant and changes nothing."""
from alembic import command
import psycopg
import pytest
from sqlalchemy import text

from rubric_backfill_fixtures import Seed, digests, notices, plane
from scripts.apply_schema_one_shot import apply_schema_one_shot

__all__ = ["plane"]
FILE = "rubric-global-read.sql"
COUNTS = ("sessions {}; score_runs {}; memory_entries {}; memory_chunks {}; scenario_revisions {}; "
          "jobs open {}; jobs closed {}")
EMPTY = COUNTS.format(*[0] * 7)
SCOPE = "; registered tenants only; the backfill counts families in every tenant"


def _expected(rubrics, families):
    one, two, none, session_only, profiled, job_only = rubrics
    f1, f2, f3, f4, f5 = families
    lines = {
        one: [f"rubric {one} version 1.0; analytics_score_completions 1",
              f"  tenant tenant_a: families {f1} published/active; " + COUNTS.format(1, 1, 1, 1, 1, 0, 1)],
        two: [f"rubric {two} version 1.0; analytics_score_completions 0",
              f"  tenant tenant_a: families {f2} published/active; {EMPTY}",
              "  tenant tenant_b: families " + ", ".join(f"{f} published/active" for f in sorted([f3, f4]))
              + "; " + COUNTS.format(0, 0, 0, 0, 0, 1, 0)],
        none: [f"rubric {none} version 1.0; analytics_score_completions 0"],
        session_only: [f"rubric {session_only} version 1.0; analytics_score_completions 0",
                       "  tenant tenant_b: families none; " + COUNTS.format(1, 0, 0, 0, 0, 0, 0)],
        profiled: [f"rubric {profiled} version 1.0; analytics_score_completions 0",
                   f"  tenant tenant_c: families {f5} published/active; {EMPTY}"],
        job_only: [f"rubric {job_only} version 1.0; analytics_score_completions 0",
                   "  tenant tenant_d: families none; " + COUNTS.format(0, 0, 0, 0, 0, 1, 0)],
    }
    return ["rubric-global-read: " + line for rubric in sorted(lines) for line in lines[rubric]] + [
        "rubric-global-read: 6 global rubrics; by family: 2 one tenant, 1 several, 3 none; "
        "by any reference: 4 one tenant, 1 several, 1 none" + SCOPE]


@pytest.mark.parametrize("post_roll_revision", (
    "20261111_0001_judge_checkpoints", "20261115_0001_score_promotions", "20261113_0001_call_metrics",
    "20261202_0001_query_indexes",
))
def test_global_read_lists_each_reference_per_tenant_and_changes_nothing(capsys, plane, post_roll_revision):
    with plane.engine.begin() as conn:
        seed = Seed(conn)
        seed.org("tenant_a"), seed.org("tenant_b")
        rubrics = one, two, none, session_only, profiled, job_only = [seed.rubric() for _ in range(6)]
        owned = seed.rubric("tenant_b")
        f1 = seed.family("tenant_a", one)
        session = seed.session("tenant_a", f1, one)
        seed.score_run("tenant_a", session, one)
        seed.memory_chunk("tenant_a", seed.memory_entry("tenant_a", one), one)
        seed.analytics(one)
        seed.revision("tenant_a", f1, one)
        seed.job("tenant_a", "completed", one, in_result=True)
        # tenant_b references `two` twice: as an attempt rubric and as a family rubric.
        f2, f3, f4 = seed.family("tenant_a", two), seed.family("tenant_b", owned, [two]), seed.family("tenant_b", two)
        seed.job("tenant_b", "pending", two)
        seed.session("tenant_b", f3, session_only)
        # tenant_c has only a public profile; tenant_d has only a job, so only job_dispatch_summary names it.
        seed.public_profile("tenant_c")
        f5 = seed.family("tenant_c", profiled)
        seed.job("tenant_d", "retrying", job_only)
    before = digests(plane)

    assert notices(capsys, plane, FILE) == _expected(rubrics, (f1, f2, f3, f4, f5))
    assert digests(plane) == before

    # The file also runs after the rubric write policies and the job idempotency index.
    with plane.engine.begin() as conn:
        conn.execute(text("UPDATE task_families SET rubric_id = :owned, flow_config = '{}'::json"), {"owned": owned})
    command.upgrade(plane.cfg, post_roll_revision)
    assert notices(capsys, plane, FILE)[-1] == (
        "rubric-global-read: 6 global rubrics; by family: 0 one tenant, 0 several, 6 none; "
        "by any reference: 4 one tenant, 0 several, 2 none" + SCOPE)


def test_global_read_refuses_an_unknown_version(capsys, plane):
    with plane.engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = '20261102_0001_revision_format'"))
    with pytest.raises(psycopg.Error, match="alembic_version was not one of 20261107_0001_thought_heading"):
        apply_schema_one_shot(database_url=plane.url, filename=FILE)
