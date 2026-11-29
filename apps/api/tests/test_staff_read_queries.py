"""Staff reads keep their payloads and query budget as a cohort grows (#405)."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from random import Random
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, event, select, text, update
from sqlalchemy.engine import Engine

from helpers import create_frozen_session, persist_scored_result, steps_score
from app.core.principal_context import PrincipalContext, with_principal
from app.schemas.contracts import AssessmentRun, Interpretation, Report
from app.schemas.contracts import ReviewBlindnessReceipt
from app.core.security import UserContext
from app.services import (
    assessment_runs,
    assessment_runs_records as run_records,
    calibration_sample,
    employer_read_models,
    fairness,
    submission_reviews,
)
from app.api.v1.endpoints import appeals, audit
from app.repositories.runtime import session_repository
from app.repositories.store import store
from staff_payload_fixture import normalize_payload
from domain_clocks import freeze_clocks


@contextmanager
def statements(*, parameter_counts=None):
    queries = []

    def record(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)
        if parameter_counts is not None:
            parameter_counts.append(len(parameters))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield queries
    finally:
        event.remove(Engine, "before_cursor_execute", record)


@contextmanager
def returned_rows():
    rows = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith(("SELECT", "WITH")) and "set_config(" not in statement:
            rows.append(max(cursor.rowcount, 0))

    event.listen(Engine, "after_cursor_execute", record)
    try:
        yield rows
    finally:
        event.remove(Engine, "after_cursor_execute", record)


def seed_staff_run(count, *, tenant_id="tenant_a", template=None, run=None, distinct_case_snapshots=False):
    # Golden payloads hold a family with no unit.
    template = template or create_frozen_session(tenant_id=tenant_id, status="submitted", rubric_key="description", unit=False)
    now = datetime(2026, 10, 18, tzinfo=timezone.utc)
    if run is None:
        run = AssessmentRun(tenant_id=tenant_id, task_family_id=template.task_family_id,
                            title="scale", attempt_keys=["attempt_1"], status="active", created_at=now, updated_at=now)
        store.assessment_runs[run.id] = {**run.model_dump(mode="json"), "organization_id": tenant_id}
        cohort_id = uuid4()
        store.calibration_cohorts[cohort_id] = dict(id=str(cohort_id), tenant_id=tenant_id, cohort_id="default", label="fixture")
    for index in range(count):
        sid = uuid4()
        session = template.model_copy(update={
            "id": sid, "candidate_id": str(sid), "created_at": now + timedelta(seconds=index),
            "updated_at": now + timedelta(seconds=index)})
        if distinct_case_snapshots:
            session.instrument_snapshot = {**template.instrument_snapshot, "case": {
                **template.instrument_snapshot["case"], "updated_at": datetime.now(timezone.utc).isoformat(),
            }}
        session_repository.save_session(session)
        score = steps_score(sid, scored_at=now)
        persist_scored_result(sid, score, tenant_id=tenant_id,
                              report=Report(session_id=sid, score_result=score, interpretation=Interpretation(summary="fixture")))
        pid = uuid4()
        job_id = uuid4()
        store.job_runs[job_id] = dict(id=str(job_id), tenant_id=tenant_id, created_by="staff", job_type="score",
                                      target_type="session", target_id=str(sid), status="failed_permanent",
                                      request_payload={}, error_code="fixture", created_at=now, updated_at=now)
        store.assessment_participants[pid] = dict(
            id=str(pid), organization_id=tenant_id, run_id=str(run.id), task_family_id=str(template.task_family_id),
            session_id=str(sid), participant_label=str(pid), participant_email=f"{pid}@example.test",
            launch_token_hash=uuid4().hex + uuid4().hex, launch_metadata={}, score_job_id=str(job_id),
            created_at=now + timedelta(seconds=index), updated_at=now,
        )
        review_id = uuid4()
        receipt = ReviewBlindnessReceipt(receipt_id=str(uuid4()), instrument_hash="fixture", rubric_version="1").model_dump(mode="json")
        dimensions = [{"name": "Description", "weight": 100.0, "score": 3.0}]
        review = dict(tenant_id=tenant_id, session_id=str(sid), reviewer_id="staff", review_mode="blind_calibration",
                      blindness_receipt=receipt, composite_score=3.0, dimension_scores=dimensions,
                      created_at=now + timedelta(seconds=index), updated_at=now + timedelta(seconds=index))
        store.submission_reviews[review_id] = {**review, "id": str(review_id)}
        calibration_id = uuid4()
        store.calibration_scores[calibration_id] = {**review, "id": str(calibration_id), "review_id": str(review_id), "cohort_id": "default"}
        appeal_id = uuid4()
        store.appeal_requests[appeal_id] = dict(id=str(appeal_id), tenant_id=tenant_id, session_id=str(sid),
                                               candidate_id=str(sid), reason="fixture", status="submitted",
                                               created_at=now + timedelta(seconds=index), updated_at=now)
        fairness_id = uuid4()
        store.fairness_smoke_runs[fairness_id] = dict(
            id=str(fairness_id), tenant_id=tenant_id, scope="tenant_all", status="completed", summary={},
            evidence_refs={"analyzed_session_ids": []} if index else {}, created_at=now + timedelta(seconds=index))
        for resource_type in ("assessment_run", "unrelated"):
            store.audit_logs.append(dict(id=str(uuid4()), tenant_id=tenant_id, actor_role="admin", action="fixture",
                                         resource_type=resource_type, resource_id=str(run.id), metadata={}, created_at=now))
    return template, run


VIEWS = ["run", "dashboard", "cases", "case_detail", "cohorts", "candidates", "reports", "queue", "reviewer", "anchor",
         "calibration", "calibration_snapshot", "submission_snapshot", "fairness", "fairness_list", "appeals", "audit"]


def staff_views(run, template, tenant_id):
    user = UserContext(role="admin", user_id="staff", organization_id=tenant_id, org_slug=tenant_id)
    first = min(run_records._participant_payloads(run.id, tenant_id), key=lambda row: row["created_at"])
    session_id = UUID(first["session_id"])
    return {
        "run": lambda: assessment_runs.get_assessment_dashboard(run_id=run.id, tenant_id=tenant_id),
        "dashboard": lambda: employer_read_models.dashboard(tenant_id),
        "cases": lambda: employer_read_models.cases_index(tenant_id),
        "case_detail": lambda: employer_read_models.case_detail(tenant_id, UUID(template.instrument_snapshot["case"]["id"])),
        "cohorts": lambda: employer_read_models.cohorts_dashboard(tenant_id),
        "candidates": lambda: employer_read_models.candidates_index(tenant_id),
        "reports": lambda: employer_read_models.reports_index(tenant_id),
        "queue": lambda: employer_read_models.review_queue(tenant_id),
        "reviewer": lambda: employer_read_models.reviewer_profile(tenant_id, "staff"),
        "anchor": lambda: employer_read_models.anchor_detail(tenant_id, "description"),
        "calibration": lambda: calibration_sample.evaluate_calibration_sample(store, tenant_id=tenant_id),
        "calibration_snapshot": lambda: submission_reviews.get_calibration_snapshot("default", user),
        "submission_snapshot": lambda: submission_reviews.get_submission_snapshot(session_id, user),
        "fairness": lambda: fairness._score_observations(tenant_id),
        "fairness_list": lambda: fairness.list_fairness_smoke_runs_for_tenant(tenant_id),
        "appeals": lambda: appeals.list_appeals(user),
        "audit": lambda: audit.list_audit_logs(resource_type="assessment_run", action=None, user=user),
    }


@pytest.mark.parametrize("view", VIEWS)
def test_staff_statement_count_does_not_grow(client, view):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)
        calls = staff_views(run, template, "tenant_a")
        calls[view]()  # Warm the tenant routing cache outside the measured request.
        small_parameters, large_parameters = [], []
        with statements(parameter_counts=small_parameters) as small:
            calls[view]()
        seed_staff_run(18, template=template, run=run)
        with statements(parameter_counts=large_parameters) as large:
            calls[view]()
        assert len(small) == len(large), (len(small), len(large))
        if view in {"candidates", "reports", "submission_snapshot"}:
            assert sum(small_parameters) == sum(large_parameters)


@pytest.mark.parametrize("view", ["cohorts", "dashboard", "cases"])
def test_report_facts_plan_evaluates_score_lookups_once_per_session(client, view):
    from app.db.router import get_session_for_tenant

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
            if node.get("Relation Name") in {"score_results", "score_runs"}:
                scans.append(node)
        assert scans
        # Eight scored sessions and one unscored template. Each serving lookup
        # may read runs once; results may also be read once for the existence check.
        for table, lookups in (("score_runs", 1), ("score_results", 2)):
            loops = sum(node["Actual Loops"] for node in scans if node["Relation Name"] == table)
            assert 0 < loops <= 9 * lookups, (table, loops, plan)


@pytest.mark.parametrize("state,error", [
    ("current", None),
    ("noncurrent", "has score results but no completed current run"),
    ("running", "has score results but no completed current run"),
    ("missing_report", "has a completed current result but no report"),
    ("missing_result", "has a report but no backing score result"),
])
def test_report_facts_preserve_serving_and_any_result_integrity(client, state, error):
    from app.db.router import get_session_for_tenant
    from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
    from app.repositories.sql_store import ScoreServingIntegrityError
    from app.services.score_run import RubricProvenance, record_score_run

    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(1)
        sid = UUID(run_records._participant_payloads(run.id, "tenant_a")[0]["session_id"])
        report = store.reports[sid]
        result_id = UUID(report["score_result"]["id"])
        if state in {"noncurrent", "running"}:
            with get_session_for_tenant("tenant_a") as db:
                db.execute(update(ScoreRunModel).where(
                    ScoreRunModel.tenant_id == "tenant_a", ScoreRunModel.session_id == str(sid),
                ).values(**({"is_current": False} if state == "noncurrent" else {"status": "running"})))
                db.commit()
        if state in {"noncurrent", "running", "missing_report", "missing_result"}:
            # Non-serving results must fail even without a report.
            model = ScoreResultModel if state == "missing_result" else ReportModel
            with get_session_for_tenant("tenant_a") as db:
                db.execute(delete(model).where(model.tenant_id == "tenant_a", model.session_id == str(sid)))
                db.commit()
        else:
            # Several results can reference one run. The first ID still wins.
            lowest_id = UUID(int=1)
            score = store.scores[result_id]
            store.scores[lowest_id] = {**score, "id": str(lowest_id)}
            historical = record_score_run(
                tenant_id="tenant_a", session_id=str(sid), scorer_version=score["scorer_version"],
                rubric=RubricProvenance(rubric_record_id="test-rubric", version=score["rubric_version"],
                                       owner_tenant_id=None),
                status="completed", is_current=False,
            )
            store.scores[UUID(int=0)] = {**score, "id": str(UUID(int=0)), "score_run_id": historical["id"]}
            store.reports[sid] = {**report, "score_result": {**report["score_result"], "id": str(lowest_id)}}
            result_id = lowest_id
        if error:
            with pytest.raises(ScoreServingIntegrityError, match=error):
                employer_read_models._report_facts("tenant_a")
        else:
            facts = employer_read_models._report_facts("tenant_a")
            with get_session_for_tenant("tenant_a") as db:
                rows = {row.session_id: row for row in db.execute(select(facts))}
            assert len(rows) == 2
            assert rows[str(sid)].serving_id == rows[str(sid)].embedded_id == str(result_id)
            assert rows[str(sid)].has_report and rows[str(sid)].any_result
            assert rows[str(sid)].score == 0.7
            assert rows[str(sid)].case_id == template.instrument_snapshot["case"]["id"]
            assert rows[str(template.id)].serving_id is None
            assert not rows[str(template.id)].has_report and not rows[str(template.id)].any_result


def corrupt_instrument_snapshot(session, corruption):
    from copy import deepcopy

    snapshot = deepcopy(session.instrument_snapshot)
    if corruption == "empty":
        snapshot = {}
    elif corruption == "case_shape":
        snapshot["case"] = []
    elif corruption == "missing_key":
        del snapshot["pack"]
    else:
        snapshot["case"]["tenant_id"] = "tenant_other"
    store.sessions[session.id] = {**store.sessions[session.id], "instrument_snapshot": snapshot}


@pytest.mark.parametrize("corruption,view", [("empty", "dashboard"), ("case_tenant", "cohorts")])
def test_dashboard_and_cohorts_allow_corrupt_instrument_snapshots(client, monkeypatch, corruption, view):
    from app.repositories.sql_store import ScoreServingIntegrityError

    monkeypatch.setattr(employer_read_models, "_now", lambda: datetime(2026, 10, 18, tzinfo=timezone.utc))
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)
        call = staff_views(run, template, "tenant_a")[view]
        expected = call()
        row = run_records._participant_payloads(run.id, "tenant_a")[0]
        corrupt_instrument_snapshot(session_repository.get_session(UUID(row["session_id"])), corruption)
        assert call() == expected
        session_id = UUID(row["session_id"])
        report = store.reports[session_id]
        store.reports[session_id] = {**report, "score_result": {**report["score_result"], "id": str(uuid4())}}
        with pytest.raises(ScoreServingIntegrityError):
            call()


@pytest.mark.parametrize("view", ["cases", "case_detail"])
def test_case_statistics_report_disagreement_uses_report_error(client, monkeypatch, view):
    from app.repositories.runtime import scoring_repository

    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)
        row = run_records._participant_payloads(run.id, "tenant_a")[0]
        session_id = UUID(row["session_id"])
        report = store.reports[session_id]
        store.reports[session_id] = {**report, "score_result": {**report["score_result"], "id": str(uuid4())}}
        get_report = scoring_repository.get_report

        def repair_then_read(requested_id):
            # A repair between the SQL check and Python read must still fail explicitly.
            store.reports[session_id] = report
            return get_report(requested_id)

        monkeypatch.setattr(scoring_repository, "get_report", repair_then_read)
        with pytest.raises(RuntimeError, match="^session_report_facts_integrity_mismatch$"):
            staff_views(run, template, "tenant_a")[view]()


def test_case_statistics_allow_present_null_snapshot_keys(client):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)
        row = run_records._participant_payloads(run.id, "tenant_a")[0]
        session_id = UUID(row["session_id"])
        session = store.sessions[session_id]
        session["instrument_snapshot"]["pack"] = None
        store.sessions[session_id] = session
        assert employer_read_models.cases_index("tenant_a").items[0].candidate_count == 3
        assert employer_read_models.case_detail("tenant_a", UUID(template.instrument_snapshot["case"]["id"])).candidate_count == 3


def test_run_dashboard_matches_individual_reads_and_excludes_other_tenants(client):
    from app.services.org_directory import ensure_organization

    ensure_organization("tenant_b")
    with with_principal(PrincipalContext("tenant_b", "staff", "staff", ("admin",))):
        seed_staff_run(2, tenant_id="tenant_b")
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        _, run = seed_staff_run(2)
        rows = sorted(run_records._participant_payloads(run.id, "tenant_a"), key=lambda row: row["created_at"])
        expected = [assessment_runs._participant_with_runtime_fields(row, tenant_id="tenant_a") for row in rows]
        actual = assessment_runs.get_assessment_dashboard(run_id=run.id, tenant_id="tenant_a")
        assert actual.participants == expected
        assert actual.summary.participant_count == 2
        assert {row.id for row in actual.participants} == {UUID(row["id"]) for row in rows}


@pytest.mark.parametrize("view", VIEWS)
def test_staff_reads_exclude_other_tenant_rows(client, monkeypatch, view):
    from app.services.org_directory import ensure_organization

    monkeypatch.setattr(employer_read_models, "_now", lambda: datetime(2026, 10, 18, tzinfo=timezone.utc))
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)
        call = staff_views(run, template, "tenant_a")[view]
        expected = call()
    ensure_organization("tenant_b")
    with with_principal(PrincipalContext("tenant_b", "staff", "staff", ("admin",))):
        seed_staff_run(2, tenant_id="tenant_b")
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        assert call() == expected


def test_staff_payloads_match_integrated_release(client, monkeypatch):
    # Captured on this fixture in a disposable DB before L539 and L541, which
    # changed only score fields and the family protocol.
    # Preserve time offsets and ID relationships across all views.
    from app.services import source_packs

    random = Random(405)
    monkeypatch.setattr(__name__ + ".uuid4", lambda: UUID(int=random.getrandbits(128)))
    now = datetime(2026, 10, 18, tzinfo=timezone.utc)

    class FixtureDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            # Keep template defaults distinct from the two participant timestamps.
            value = now + timedelta(seconds=2)
            return value.astimezone(tz) if tz is not None else value.replace(tzinfo=None)

    freeze_clocks(monkeypatch, FixtureDatetime, now)
    monkeypatch.setattr(source_packs, "datetime", FixtureDatetime)
    for module in (assessment_runs, employer_read_models, submission_reviews):
        monkeypatch.setattr(module, "_now", lambda: now)
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)
        rows = run_records._participant_payloads(run.id, "tenant_a")
        payload = {name: call() for name, call in staff_views(run, template, "tenant_a").items()}
        actual = normalize_payload(payload, rows, run, template, now)
    expected = json.loads((Path(__file__).parent / "fixtures" / "staff_read_payloads.json").read_text())
    assert actual == expected


def test_candidate_appeals_fetch_only_owned_rows(client):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)
        rows = run_records._participant_payloads(run.id, "tenant_a")
        candidate = UserContext(role="candidate", user_id=rows[0]["session_id"],
                                organization_id="tenant_a", org_slug="tenant_a")
        expected = appeals.list_appeals(candidate)
        assert len(expected.items) == 1
        with statements() as small, returned_rows() as small_rows:
            appeals.list_appeals(candidate)
        seed_staff_run(18, template=template, run=run)
        with statements() as large, returned_rows() as large_rows:
            assert appeals.list_appeals(candidate) == expected
        assert len(small) == len(large)
        assert sum(small_rows) == sum(large_rows) == 1


def test_unlaunched_run_query_count_does_not_grow(client):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)

        def unlaunch():
            for row in run_records._participant_payloads(run.id, "tenant_a"):
                store.assessment_participants[UUID(row["id"])] = {**row, "session_id": None}

        unlaunch()
        with statements() as small:
            response = assessment_runs.get_assessment_dashboard(run_id=run.id, tenant_id="tenant_a")
        assert all(participant.session_id is None for participant in response.participants)
        seed_staff_run(18, template=template, run=run)
        unlaunch()
        with statements() as large:
            assessment_runs.get_assessment_dashboard(run_id=run.id, tenant_id="tenant_a")
        assert len(small) == len(large)


@pytest.mark.parametrize("scores,expected", [((0.04, 0.55), 2), ((0.09, 0.5), 1), ((0.06, 0.93), 2), ((0.41, 0.98), 3)])
def test_case_medians_preserve_original_rounding(client, scores, expected):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)
        participants = run_records._participant_payloads(run.id, "tenant_a")
        for participant, score in zip(participants, scores, strict=True):
            sid = UUID(participant["session_id"])
            report = store.reports[sid]
            store.reports[sid] = {**report, "score_result": {**report["score_result"], "overall_score": score}}
            from app.db.session import SessionLocal
            from app.models.entities import ScoreResultModel
            with SessionLocal.begin() as db:
                db.get(ScoreResultModel, report["score_result"]["id"]).overall_score = score
        case_id = UUID(template.instrument_snapshot["case"]["id"])
        detail = employer_read_models.case_detail("tenant_a", case_id)
        row = next(item for item in employer_read_models.cases_index("tenant_a").items if item.id == case_id)
        assert detail.median_score_out_of_5 == row.median_score_out_of_5 == expected


def test_queue_skips_stale_reports_for_fully_rated_sessions(client):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        _, run = seed_staff_run(2)
        participants = run_records._participant_payloads(run.id, "tenant_a")
        sid = UUID(participants[0]["session_id"])
        review = store.submission_reviews.values_where(tenant_id="tenant_a", session_id=str(sid))[0]
        review_id = uuid4()
        store.submission_reviews[review_id] = {**review, "id": str(review_id), "reviewer_id": "second"}
        report = store.reports[sid]
        store.reports[sid] = {**report, "score_result": {**report["score_result"], "id": str(uuid4())}}
        result = employer_read_models.review_queue("tenant_a")
        assert [item.session_id for item in result.items] == [UUID(participants[1]["session_id"])]


@pytest.mark.parametrize("name", ["\t", "\n", "\u00a0"])
def test_anchor_whitespace_name_preserves_overall_fallback(client, name):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        seed_staff_run(2)
        for review in store.submission_reviews.values_where(tenant_id="tenant_a"):
            store.submission_reviews[UUID(review["id"])] = {
                **review, "review_mode": "assisted", "dimension_scores": [{"name": name, "weight": 100, "score": 3}],
            }
        result = employer_read_models.anchor_detail("tenant_a", "overall")
        assert result.header.label == "Overall"
        assert len(result.citations) == 2


def test_dashboard_does_not_fetch_unrelated_runs(client):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        _, run = seed_staff_run(2)
        employer_read_models.dashboard("tenant_a")
        with returned_rows() as before:
            expected = employer_read_models.dashboard("tenant_a")
        for _ in range(18):
            extra = run.model_copy(update={"id": uuid4()})
            store.assessment_runs[extra.id] = {**extra.model_dump(mode="json"), "organization_id": "tenant_a"}
        with returned_rows() as after:
            assert employer_read_models.dashboard("tenant_a") == expected
        assert sum(before) == sum(after)


def test_cohort_median_matches_original_with_bounded_rows_and_tenant_scope(client):
    from statistics import median
    from app.services.org_directory import ensure_organization

    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)
        for row, score in zip(submission_reviews._cohort_scores("tenant_a"), (1.09, 4.5), strict=True):
            store.calibration_scores[UUID(row["id"])] = {**row, "composite_score": score}
        expected = round(median(float(row["composite_score"]) for row in submission_reviews._cohort_scores("tenant_a")), 2)
        with statements() as small, returned_rows() as small_rows:
            assert submission_reviews._cohort_median("tenant_a") == expected
        seed_staff_run(18, template=template, run=run)
        expected = round(median(float(row["composite_score"]) for row in submission_reviews._cohort_scores("tenant_a")), 2)
        with statements() as large, returned_rows() as large_rows:
            assert submission_reviews._cohort_median("tenant_a") == expected
        assert len(small) == len(large)
        assert sum(small_rows) == sum(large_rows) == 1
    ensure_organization("tenant_b")
    with with_principal(PrincipalContext("tenant_b", "staff", "staff", ("admin",))):
        seed_staff_run(2, tenant_id="tenant_b")
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        assert submission_reviews._cohort_median("tenant_a") == expected


@pytest.mark.parametrize("view,location", [("cases", "task_prompt"), ("case_detail", "case")])
def test_case_statistics_preserve_nul_escape_snapshots(client, view, location):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)
        call = staff_views(run, template, "tenant_a")[view]
        expected = call().model_dump_json()
        sid = UUID(run_records._participant_payloads(run.id, "tenant_a")[0]["session_id"])
        payload = store.sessions[sid]
        snapshot = payload["instrument_snapshot"]
        target = snapshot["case"] if location == "case" else snapshot
        key = "scenario" if location == "case" else "task_prompt"
        target[key] += r"\u0000" + "\x00"
        store.sessions[sid] = payload
        assert call().model_dump_json() == expected
        assert store.sessions[sid]["instrument_snapshot"] == snapshot


def remaining_staff_payload(client, monkeypatch):
    from app.services import source_packs
    from app.models.entities import SubmissionReviewModel, CalibrationScoreModel
    from app.db.router import get_session_for_tenant

    random = Random(425)
    monkeypatch.setattr(__name__ + ".uuid4", lambda: UUID(int=random.getrandbits(128)))
    now = datetime(2026, 10, 18, tzinfo=timezone.utc)

    class FixtureDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            value = now + timedelta(minutes=1)
            return value.astimezone(tz) if tz is not None else value.replace(tzinfo=None)

    freeze_clocks(monkeypatch, FixtureDatetime, now)
    monkeypatch.setattr(source_packs, "datetime", FixtureDatetime)
    for module in (assessment_runs, employer_read_models, submission_reviews):
        monkeypatch.setattr(module, "_now", lambda: now)
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(25)
        participants = sorted(run_records._participant_payloads(run.id, "tenant_a"), key=lambda row: row["created_at"])
        for index, participant in enumerate(participants):
            sid = UUID(participant["session_id"])
            review = store.submission_reviews.values_where(tenant_id="tenant_a", session_id=str(sid))[0]
            reviewed_at = now + timedelta(seconds=index)
            scores = (2.675, 2.685, 3.75, 4.25, 1.05)
            dimensions = [{"name": "Description", "weight": 100, "score": scores[index % len(scores)]}]
            if index == 9:
                dimensions.append({"name": " description ", "weight": 0, "score": 4.95})
            if index == 11:
                dimensions[0]["name"] = "Missing dimension"
            store.submission_reviews[review["id"]] = review | {
                "created_at": reviewed_at, "updated_at": reviewed_at, "dimension_scores": dimensions,
                "composite_score": scores[index % len(scores)],
            }
            if index < 4:
                with get_session_for_tenant("tenant_a") as db:
                    db.execute(delete(CalibrationScoreModel).where(CalibrationScoreModel.session_id == str(sid)))
                    db.execute(delete(SubmissionReviewModel).where(SubmissionReviewModel.session_id == str(sid)))
                    db.commit()
                overrides = {"Description": 0.21, "Missing dimension": 0.565} if index == 0 else {}
                store.human_reviews[sid] = dict(session_id=str(sid), tenant_id="tenant_a", reviewer_id="staff",
                    dimension_overrides=overrides, override_overall_score=0.69 if index == 1 else None,
                    notes_markdown="fixture" if index != 3 else None, updated_at=reviewed_at)
            if index in (0, 1, 2, 3, 17):
                store.review_queue[sid] = dict(session_id=str(sid), tenant_id="tenant_a", status="open", reason="fixture",
                    created_by="staff", created_at=reviewed_at, updated_at=reviewed_at)
            if index in (12, 13):
                store.sessions[sid] = store.sessions[sid] | ({"status": "void"} if index == 12 else {"is_preview": True})
            if index == 14:
                store.assessment_participants[participant["id"]] = participant | {"revoked_at": now, "attempt_group_id": "source-group"}
            if index == 16:
                store.assessment_participants[participant["id"]] = participant | {
                    "source_session_id": participants[14]["session_id"], "attempt_group_id": "source-group", "attempt_index": 2,
                }
            if index == 17:
                store.assessment_participants[participant["id"]] = participant | {"participant_label": "\t "}
        # Do not inherit planner statistics from a preceding large-cohort test.
        with get_session_for_tenant("tenant_a") as db:
            db.execute(text("ANALYZE sessions, assessment_participants, submission_reviews, human_reviews, calibration_scores"))
            db.commit()
        calls = staff_views(run, template, "tenant_a")
        payload = {view: calls[view]() for view in ("reviewer", "anchor", "queue", "submission_snapshot")}
        return normalize_payload(payload, participants, run, template, now)


def test_remaining_staff_payloads_match_before_425(client, monkeypatch):
    # Captured before the staff read refactor with the same L539 seed values.
    actual = remaining_staff_payload(client, monkeypatch)
    expected = json.loads((Path(__file__).parent / "fixtures" / "staff_remaining_payloads.json").read_text())
    # Compare the serialized response, including score ties and float rendering.
    assert json.dumps(actual, ensure_ascii=False) == json.dumps(expected, ensure_ascii=False)


def test_remaining_staff_reads_preserve_empty_sets(client):
    from fastapi import HTTPException

    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        session = create_frozen_session(tenant_id="tenant_a", status="submitted")
        assert employer_read_models.review_queue("tenant_a").model_dump_json() == '{"items":[]}'
        assert employer_read_models.submission_navigation("tenant_a", session.id) is None
        for call in (lambda: employer_read_models.reviewer_profile("tenant_a", "staff"),
                     lambda: employer_read_models.anchor_detail("tenant_a", "quality")):
            with pytest.raises(HTTPException) as error:
                call()
            assert error.value.status_code == 404


@pytest.mark.parametrize("view,limit", [("reviewer", 10), ("anchor", 20), ("queue", 25), ("navigation", 0)])
def test_remaining_staff_id_binds_stay_within_selected_rows(client, view, limit):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(25)
        ids = {row["session_id"] for row in run_records._participant_payloads(run.id, "tenant_a")}
        calls = staff_views(run, template, "tenant_a")
        calls["navigation"] = lambda: employer_read_models.submission_navigation("tenant_a", UUID(next(iter(ids))))
        expanding = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            if context.compiled is not None:
                for parameter in context.compiled.post_compile_params:
                    if parameter.expanding and any(str(value) in ids for value in parameter.value):
                        expanding.append(len(parameter.value))

        event.listen(Engine, "before_cursor_execute", capture)
        try:
            calls[view]()
        finally:
            event.remove(Engine, "before_cursor_execute", capture)
        assert max(expanding, default=0) <= limit


@pytest.mark.parametrize("places", [1, 2])
def test_staff_score_rounding_matches_python_binary_ties(client, places):
    from app.db.router import get_session_for_tenant
    from app.services.staff_review_queries import rounded_sql

    # SQL numeric casts and half-away-from-zero rounding disagree with Python here.
    values = [0.0, -0.0, -0.0001, 0.21 * 5, 0.565 * 5, 1.05, 1.15, 2.675, 2.685, 3.125, 4.95, -0.005]
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        with get_session_for_tenant("tenant_a") as db:
            query = text("SELECT " + rounded_sql(":score", places))
            for value in values:
                assert json.dumps(db.scalar(query, {"score": value})) == json.dumps(round(value, places))


def test_submission_neighbors_match_queue_with_ties_and_empty_edges(client):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        _, run = seed_staff_run(80)
        now = datetime(2026, 10, 18, tzinfo=timezone.utc)
        participants = run_records._participant_payloads(run.id, "tenant_a")
        for index, row in enumerate(participants):
            sid = row["session_id"]
            if index % 2 == 0:
                store.review_queue[sid] = dict(session_id=sid, tenant_id="tenant_a", status="open", reason="fixture",
                    created_by="staff", created_at=now, updated_at=now)
            else:
                review = store.submission_reviews.values_where(tenant_id="tenant_a", session_id=sid)[0]
                store.submission_reviews[review["id"]] = review | {"updated_at": now}
        queue = employer_read_models.review_queue("tenant_a").items
        assert len(queue) == 80
        for index, item in enumerate(queue):
            with returned_rows() as transferred:
                actual = employer_read_models.submission_navigation("tenant_a", item.session_id)
            assert dict(actual) == {
                "session_id": str(item.session_id), "position": index + 1, "total": len(queue),
                "previous": str(queue[index - 1].session_id) if index else None,
                "next": str(queue[index + 1].session_id) if index + 1 < len(queue) else None,
            }
            assert max(transferred) == 1
        assert [item.session_id for item in queue[:40]] == sorted(
            UUID(row["session_id"]) for row in participants[::2]
        )
        assert [item.session_id for item in queue[40:]] == sorted(
            UUID(row["session_id"]) for row in participants[1::2]
        )


def test_reviewer_bias_keeps_python_sum_at_rounding_boundary(client):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        seed_staff_run(4)
        values = (4.1, 4.1, 4.1, 3.8)
        for row, value in zip(store.submission_reviews.values_where(tenant_id="tenant_a"), values, strict=True):
            store.submission_reviews[row["id"]] = row | {
                "dimension_scores": [{"name": "Description", "weight": 100, "score": value}],
            }
        expected = round(sum(round(value - 3.0, 2) for value in values) / len(values), 2)
        assert expected == 1.03
        result = employer_read_models.reviewer_profile("tenant_a", "staff")
        assert result.dim_bias[0].delta_numeric == expected


def test_reviewer_statistics_still_validate_reports_of_revoked_sessions(client):
    from app.repositories.sql_store import ScoreServingIntegrityError

    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        _, run = seed_staff_run(1)
        participant = run_records._participant_payloads(run.id, "tenant_a")[0]
        store.assessment_participants[participant["id"]] = participant | {
            "revoked_at": datetime(2026, 10, 18, tzinfo=timezone.utc),
        }
        sid = UUID(participant["session_id"])
        report = store.reports[sid]
        store.reports[sid] = report | {"score_result": report["score_result"] | {"id": str(uuid4())}}
        with pytest.raises(ScoreServingIntegrityError):
            employer_read_models.reviewer_profile("tenant_a", "staff")


def test_review_activity_and_citations_use_id_order_on_timestamp_ties(client, monkeypatch):
    now = datetime(2026, 10, 18, tzinfo=timezone.utc)
    monkeypatch.setattr(employer_read_models, "_now", lambda: now)
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(25)
        for row in store.submission_reviews.values_where(tenant_id="tenant_a"):
            store.submission_reviews[row["id"]] = row | {"created_at": now}
        reviewed = sorted(
            store.submission_reviews.values_where(tenant_id="tenant_a", reviewer_id="staff"),
            key=lambda row: row["id"],
        )
        labels = {row["session_id"]: row["participant_label"]
                  for row in run_records._participant_payloads(run.id, "tenant_a")}
        expected_activity = [dict(ts="just now", verb="scored", obj=labels[row["session_id"]],
                                  meta=f"3.0 · {template.instrument_snapshot['case']['title']}", tone="neutral")
                             for row in reviewed[:10]]
        expected_citations = [dict(ts="just now", reviewer_initials="S", submission_id=row["session_id"],
                                   score=3.0, note="Scored Description at 3.0.", flag=None) for row in reviewed[:20]]
        profile = employer_read_models.reviewer_profile("tenant_a", "staff")
        anchor = employer_read_models.anchor_detail("tenant_a", "description")
        assert [row.model_dump() for row in profile.activity] == expected_activity
        assert [row.model_dump() for row in anchor.citations] == expected_citations


def test_review_reads_finish_without_table_statistics(client):
    from app.db.router import get_session_for_tenant
    from sqlalchemy.orm import Session as DBSession

    tables = ("sessions", "assessment_participants", "assessment_runs", "submission_reviews",
              "human_reviews", "review_queue", "reports", "score_results", "score_runs", "calibration_scores")

    def timeout(session, transaction, connection):
        connection.exec_driver_sql("SET LOCAL statement_timeout = '5s'")

    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        with get_session_for_tenant("tenant_a") as db:
            for table in tables:
                db.execute(text(f"ALTER TABLE {table} SET (autovacuum_enabled = false)"))
            db.execute(text("TRUNCATE " + ", ".join(tables) + " CASCADE"))
            db.commit()
        try:
            template, run = seed_staff_run(300)
            calls = staff_views(run, template, "tenant_a")
            participants = run_records._participant_payloads(run.id, "tenant_a")
            now = datetime(2026, 10, 18, tzinfo=timezone.utc)
            for participant in participants[:150]:
                sid = participant["session_id"]
                store.review_queue[sid] = dict(session_id=sid, tenant_id="tenant_a", status="open", reason="fixture",
                    created_by="staff", created_at=now, updated_at=now)
            sid = UUID(participants[0]["session_id"])
            with get_session_for_tenant("tenant_a") as db:
                # The shared test database may retain statistics from earlier tests.
                db.execute(text("DELETE FROM pg_statistic WHERE starelid IN "
                                "(SELECT oid FROM pg_class WHERE relname = ANY(:tables))"), {"tables": list(tables)})
                db.commit()
            event.listen(DBSession, "after_begin", timeout)
            try:
                queue = calls["queue"]().items
                assert len(queue) == 300
                assert sum(item.status == "open" for item in queue) == 150
                assert sum(item.status == "calibration_followup" for item in queue) == 150
                assert employer_read_models.submission_navigation("tenant_a", sid)["total"] == 300
                assert calls["submission_snapshot"]().queue_total == 300
            finally:
                event.remove(DBSession, "after_begin", timeout)
        finally:
            with get_session_for_tenant("tenant_a") as db:
                for table in tables:
                    db.execute(text(f"ALTER TABLE {table} RESET (autovacuum_enabled)"))
                db.commit()


def test_anchor_citations_keep_selected_sessions_during_concurrent_review(client, monkeypatch):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, _ = seed_staff_run(21)
        reviews = sorted(store.submission_reviews.values_where(tenant_id="tenant_a"),
                         key=lambda row: row["created_at"], reverse=True)
        expected = [row["session_id"] for row in reviews[:20]]
        original_session = employer_read_models.get_session_for_tenant
        inserted = False

        @contextmanager
        def insert_after_selection(tenant_id):
            nonlocal inserted
            with original_session(tenant_id) as db:
                yield db
            if not inserted:
                inserted = True
                review_id = uuid4()
                store.submission_reviews[review_id] = reviews[0] | {
                    "id": str(review_id), "session_id": str(template.id),
                    "created_at": datetime(2026, 10, 19, tzinfo=timezone.utc),
                }

        monkeypatch.setattr(employer_read_models, "get_session_for_tenant", insert_after_selection)
        result = employer_read_models.anchor_detail("tenant_a", "description")
        assert inserted
        assert [row.submission_id for row in result.citations] == expected


def test_anchor_human_override_normalizes_negative_zero(client):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        session = create_frozen_session(tenant_id="tenant_a", status="submitted")
        store.human_reviews[session.id] = dict(
            session_id=str(session.id), tenant_id="tenant_a", reviewer_id="staff",
            dimension_overrides={"Quality": -0.001}, updated_at=datetime(2026, 10, 18, tzinfo=timezone.utc),
        )
        citation = employer_read_models.anchor_detail("tenant_a", "quality").citations[0]
        assert json.dumps(citation.score) == "0.0"
        assert citation.note == "Scored Quality at 0.0."
