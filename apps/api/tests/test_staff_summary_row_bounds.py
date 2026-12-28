"""Staff summary reads return the same rows as a cohort grows (#405)."""
import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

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


VIEWS = ("dashboard", "cases", "case_detail", "cohorts", "fairness_list", "reviewer", "anchor", "submission_snapshot")


def test_summary_reads_return_bounded_rows(client):
    # One seeded cohort serves every view: seeding it is almost all of this test's time.
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(20, distinct_case_snapshots=True)
        views = staff_views(run, template, "tenant_a")

        def rows_by_view():
            analyze()
            counts = {}
            for view in VIEWS:
                with returned_rows() as rows:
                    views[view]()
                counts[view] = sum(rows)
            return counts

        rows_by_view()
        small = rows_by_view()
        seed_staff_run(180, template=template, run=run, distinct_case_snapshots=True)
        assert rows_by_view() == small


@pytest.mark.parametrize("view", ["cohorts", "dashboard", "cases"])
def test_report_facts_plan_evaluates_score_lookups_once_per_session(client, view):
    probes = []

    def capture(conn, clause, multiparams, params, execution_options):
        if "invalid_report" in getattr(clause, "selected_columns", {}):
            probes.append(clause)

    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(8)
        call = staff_views(run, template, "tenant_a")[view]
        event.listen(Engine, "before_execute", capture)
        try:
            call()
        finally:
            event.remove(Engine, "before_execute", capture)
        assert len(probes) == 1
        with get_session_for_tenant("tenant_a") as db:
            db.execute(text("ANALYZE sessions, assessment_participants, reports, score_results, score_runs"))
            sql = str(probes[0].compile(dialect=db.bind.dialect, compile_kwargs={"literal_binds": True}))
            plan = db.execute(text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql)).scalar_one()[0]["Plan"]
        pending, scans = [plan], []
        while pending:
            node = pending.pop()
            pending.extend(node.get("Plans", []))
            # A LIMIT makes the planner stop early for an invalid row that valid data never has.
            assert node["Node Type"] != "Limit"
            if node.get("Relation Name") in {"score_results", "score_runs"}:
                scans.append(node)
        assert scans
        # Eight scored sessions and one unscored template. Each serving lookup
        # may read runs once; results may also be read once for the existence check.
        for table, lookups in (("score_runs", 1), ("score_results", 2)):
            loops = sum(node["Actual Loops"] for node in scans if node["Relation Name"] == table)
            assert 0 < loops <= 9 * lookups, (table, loops, plan)
