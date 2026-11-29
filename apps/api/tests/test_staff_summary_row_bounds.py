"""Staff summary reads return the same rows as a cohort grows (#405)."""
import pytest
from sqlalchemy import text

from app.core.principal_context import PrincipalContext, with_principal
from app.db.router import get_session_for_tenant
from test_staff_read_queries import returned_rows, seed_staff_run, staff_views

# Tables that seed_staff_run writes and the eight views read. Naming them keeps ANALYZE off the
# shared catalogs, which other xdist workers on the same server also lock.
SEEDED_TABLES = ("assessment_participants, assessment_runs, calibration_scores, case_specs, fairness_smoke_runs, "
                 "job_runs, reports, rubrics, score_results, score_runs, sessions, source_packs, "
                 "submission_reviews, task_families")


def analyze():
    # Plan on the seeded rows. If autovacuum or an earlier test analyzed the emptied tables, the
    # planner reads them as empty and runs the report-facts subquery once per session.
    with get_session_for_tenant("tenant_a") as db:
        db.execute(text("ANALYZE " + SEEDED_TABLES))
        db.commit()


@pytest.mark.parametrize("view", ["dashboard", "cases", "case_detail", "cohorts", "fairness_list",
                                  "reviewer", "anchor", "submission_snapshot"])
def test_summary_reads_return_bounded_rows(client, view):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(20, distinct_case_snapshots=True)
        analyze()
        call = staff_views(run, template, "tenant_a")[view]
        call()
        with returned_rows() as small:
            call()
        seed_staff_run(180, template=template, run=run, distinct_case_snapshots=True)
        analyze()
        with returned_rows() as large:
            call()
        assert sum(small) == sum(large), (small, large)
