"""G2: statistics over one tenant that holds a live steps_v1 score and a stored row of every retired kind.

The expected numbers are the origin/main numbers of the live row alone: before the one-protocol change the
legacy, moves_v1 and key-less rows were already left out, and the unknown string is now left out too (B4). Each
retired row stores a different score than the live row, so a leak changes the numbers. Synthetic data only.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from helpers import create_two_attempt_candidate_workspace_family, persist_scored_result, steps_score
from retired_rows import RETIRED, column_value, label, store_retired_score
from session_fixture_writes import save_session_in_status
from sqlalchemy import select, update
from test_cohort_report import _seed_cohort_session, _seed_run
from test_retired_staff_reads import _review
from test_ws23_dashboard import seed_dashboard_attempt
from test_ws23_employee_links import employee_assignment as employee_assignment, upload_employees
from test_ws23_scenarios import scenario_library as scenario_library
from test_ws23_staff_auth import add_staff, bearer, complete

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.entities import CalibrationCohortModel, CalibrationScoreModel, ScoreResultModel, SubmissionReviewModel
from app.repositories.runtime import case_repository, session_repository
from app.repositories.sql_store import SQLStore
from app.repositories.store import store
from app.schemas.contracts import Interpretation, Report
from app.schemas.fairness import FairnessSmokeRunCreate
from app.services import fairness
from app.services.cohort_report import REPORTING_FLOOR
from app.services.evaluator_conformance_artifacts import scan_score_evaluator_conformance_artifacts

CODE = "scoring_protocol_retired"
RETIRED_COUNT = len(RETIRED)
# The live row: steps_score gives 0.7, which displays as 4 out of 5 (half-up). A retired row stores 0.6, which
# displays as 3, so a leaked retired row moves the median, the 25th percentile and the histogram.
LIVE_OVERALL, LIVE_OUT_OF_5 = 0.7, 4


def _mixed_run(client, admin_headers):
    """One run of one case: the first participant holds the live score, the others one retired kind each."""
    family = create_two_attempt_candidate_workspace_family()
    run = client.post("/v1/assessment-runs", headers=admin_headers, json={
        "title": "Mixed run", "task_family_id": str(family.id),
        "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"},
    }).json()
    session_ids = []
    for index in range(1 + RETIRED_COUNT):
        participant = client.post(f"/v1/assessment-runs/{run['id']}/participants", headers=admin_headers, json={
            "participant_label": f"Mixed {index}", "participant_email": f"mixed{index}@example.test"}).json()
        launch = client.post("/v1/assessment-launch", json={"token": participant["start_url"].split("token=", 1)[1]})
        session = session_repository.get_session(UUID(launch.json()["session_id"]))
        save_session_in_status(session.model_copy(update={"status": "scored"}))
        session_ids.append(session.id)
    live, *retired = session_ids
    score = steps_score(live)
    persist_scored_result(live, score, report=Report(
        session_id=live, score_result=score, interpretation=Interpretation(summary="Synthetic summary.")))
    for session_id, protocol in zip(retired, RETIRED):
        store_retired_score(session_id, protocol=protocol)
    return run["id"], live, dict(zip(map(label, RETIRED), retired))


def test_every_statistic_of_a_mixed_tenant_counts_only_the_live_score(
    client, admin_headers, reviewer_headers, operator_headers,
):
    _, live, retired = _mixed_run(client, admin_headers)
    sessions = [live, *retired.values()]

    reports = client.get("/v1/employer/reports", headers=admin_headers).json()
    assert reports["stats"]["total"] == len(sessions)
    assert {key: reports["stats"][key] for key in ("median_score_out_of_5", "p25_score_out_of_5", "p75_score_out_of_5")} \
        == dict.fromkeys(("median_score_out_of_5", "p25_score_out_of_5", "p75_score_out_of_5"), LIVE_OUT_OF_5)
    assert reports["stats"]["retired_score_excluded_count"] == RETIRED_COUNT
    assert {bucket["score_out_of_5"]: bucket["count"] for bucket in reports["histogram"]} == {
        score: int(score == LIVE_OUT_OF_5) for score in range(6)}

    case_id = case_repository.get_task_family(session_repository.get_session(live).task_family_id).case_id
    listed = next(row for row in client.get("/v1/employer/cases", headers=admin_headers).json()["items"]
                  if row["id"] == str(case_id))
    case_detail = client.get(f"/v1/employer/cases/{case_id}", headers=admin_headers).json()
    for statistics in (listed, case_detail):
        assert (statistics["candidate_count"], statistics["median_score_out_of_5"],
                statistics["retired_score_excluded_count"]) == (len(sessions), LIVE_OUT_OF_5, RETIRED_COUNT)

    smoke = fairness.create_fairness_smoke_run("tenant_a", FairnessSmokeRunCreate())
    assert smoke.evidence_refs["analyzed_session_ids"] == [str(live)]
    assert (smoke.summary["sample_size"], smoke.summary["retired_score_excluded_count"]) == (1, RETIRED_COUNT)
    assert smoke.summary["group_metrics"]["overall"]["mean_score"] == LIVE_OVERALL

    scan = scan_score_evaluator_conformance_artifacts(tenant_id="tenant_a")
    assert (scan.score_result_count, scan.report_count) == (1, 1)
    assert not {violation.session_id for violation in scan.violations} & {str(item) for item in retired.values()}

    for session_id in sessions:
        _review(session_id, "hiring_specialist_1")
    profile = client.get("/v1/employer/reviewers/hiring_specialist_1", headers=reviewer_headers).json()
    # The reviewer rates 3 and the live Discernment level is 2; a retired row (0.6, level 3) would pull the mean to 0.
    assert [(row["label"], row["n"], row["delta"], row["delta_numeric"]) for row in profile["dim_bias"]] == [
        ("Discernment", 1, "+1.00", 1.0)]
    assert (profile["retired_score_excluded_count"], profile["queue"]["done_count"]) == (RETIRED_COUNT, len(sessions))

    operator = client.get("/v1/operator/organizations/tenant_a", headers=operator_headers)
    assert operator.json()["usage"]["reports_available"] == 1, operator.text


def test_the_calibration_comparison_of_a_mixed_sample_compares_only_the_live_score(client, admin_headers):
    # The database-backed store reads the model scores from the stored reports.
    assert isinstance(store, SQLStore)
    _, live, retired = _mixed_run(client, admin_headers)
    # Both raters give Discernment 2, the live level (0.4): agreement 1.0. A retired report (0.6, level 3) would give 0.75.
    rating = [{"name": "discernment", "weight": 100, "score": 2}]
    now = datetime.now(timezone.utc)
    with SessionLocal.begin() as db:
        db.add(CalibrationCohortModel(id=str(uuid4()), tenant_id="tenant_a", cohort_id="mixed", label="Mixed"))
        db.flush()
        for session_id in (live, *retired.values()):
            for reviewer_id in ("rater_1", "rater_2"):
                review_id = str(uuid4())
                db.add(SubmissionReviewModel(
                    id=review_id, tenant_id="tenant_a", session_id=str(session_id), reviewer_id=reviewer_id,
                    review_mode="blind_calibration", dimension_scores=rating, composite_score=2.0,
                    created_at=now, updated_at=now))
                db.flush()
                db.add(CalibrationScoreModel(
                    id=str(uuid4()), tenant_id="tenant_a", cohort_id="mixed", session_id=str(session_id),
                    review_id=review_id, reviewer_id=reviewer_id, review_mode="blind_calibration",
                    blindness_receipt=_receipt(review_id), composite_score=2.0, dimension_scores=rating))

    status = client.get("/v1/calibration/assessment-sample-status", headers=admin_headers,
                        params={"min_sessions": 1, "min_raters_per_session": 2})

    assert status.status_code == 200, status.text
    by_session = {row["session_id"]: row for row in status.json()["session_statuses"]}
    assert (by_session[str(live)]["human_vs_model_agreement"], by_session[str(live)]["hvm_compared_dimensions"],
            by_session[str(live)]["score_status"]) == (1.0, 1, None)
    assert {kind: (by_session[str(session_id)]["score_status"], by_session[str(session_id)]["human_vs_model_agreement"])
            for kind, session_id in retired.items()} == dict.fromkeys(retired, (CODE, None))


def _receipt(review_id: str) -> dict:
    """A complete blindness receipt, as the blind calibration review writes it."""
    hidden = ("candidate_identity_hidden", "model_score_hidden", "cohort_context_hidden", "other_raters_hidden",
              "telemetry_hidden", "rubric_started_unrated")
    return {"receipt_id": f"receipt:{review_id}", "policy_version": "1.0", "instrument_hash": "instrument:mixed",
            "rubric_version": "rubric-v1"} | dict.fromkeys(hidden, True)


def test_the_cohort_report_of_a_mixed_run_counts_only_the_live_people(client, admin_headers):
    # The reporting floor of live people, each with both attempts scored at the default levels, and one person of
    # each retired kind with both served rows retired. A retired row (Discernment 0.6, level 3) would add a scored
    # person and a level-3 Discernment count.
    run_id = _seed_run()
    for kind in [None] * REPORTING_FLOOR + [label(protocol) for protocol in RETIRED]:
        group = str(uuid4())
        for index, role in ((1, "baseline_evidence"), (2, "final_memo")):
            session_id = _seed_cohort_session(
                status="scored", unit="Operations", role="Analyst", levels={} if kind is None else None,
                attempt_index=index, attempt_group_id=group, attempt_role=role, run_id=run_id)
            if kind is not None:
                store_retired_score(session_id, protocol=dict(zip(map(label, RETIRED), RETIRED))[kind])

    cohort = client.get("/v1/analytics/cohort-report", params={"run_id": run_id}, headers=admin_headers)

    assert cohort.status_code == 200, cohort.text
    body = cohort.json()
    people = REPORTING_FLOOR + RETIRED_COUNT
    assert (body["funnel"]["started"], body["funnel"]["scored"], body["retired_score_excluded_count"]) == (
        people, REPORTING_FLOOR, 2 * RETIRED_COUNT)
    unit = next(group for group in body["by_unit"] if group["key"] == "Operations")
    levels = {"description": 3, "delegation": 4, "discernment": 2, "diligence": 5}
    assert (unit["suppressed"], unit["scored_participant_count"]) == (False, REPORTING_FLOOR)
    assert unit["dimension_distributions"] == {
        name: {f"score_{score}": REPORTING_FLOOR * (score == level) for score in range(6)}
        for name, level in levels.items()}
    assert unit["dimension_scored_counts"] == dict.fromkeys(levels, REPORTING_FLOOR)


def test_the_organization_dashboard_of_a_mixed_population_counts_only_live_scores(
    client, operator_headers, employee_assignment,
):
    # Five live scores reach the disclosure floor; each retired row stores a higher level, so a leak moves the mean.
    org, assignment = employee_assignment
    now = datetime.now(timezone.utc)
    live_count = 5
    emails = "".join(f"p{index}@acme.example\n" for index in range(live_count + RETIRED_COUNT))
    uploaded = upload_employees(client, operator_headers, org, assignment["scenario_id"], f"email\n{emails}".encode())
    assert uploaded.status_code == 201, uploaded.text
    with SessionLocal.begin() as db:
        participants = list(db.scalars(select(AssessmentParticipantModel).where(
            AssessmentParticipantModel.run_id == assignment["run_id"]).order_by(AssessmentParticipantModel.id)))
        runs = [seed_dashboard_attempt(db, participant, entered=now - timedelta(minutes=30), completed=now,
                                       level=4 if index < live_count else 5)
                for index, participant in enumerate(participants)]
        db.flush()
        for run_id, protocol in zip(runs[live_count:], RETIRED):
            db.execute(update(ScoreResultModel).where(ScoreResultModel.score_run_id == run_id).values(
                scoring_protocol=column_value(protocol)))
    staff = bearer(complete(client, add_staff(client, operator_headers, org)))
    view = f"/v1/operator/organizations/{org['organization_id']}/portal-view/dashboard"
    for path, headers in ((view, operator_headers), ("/v1/org-portal/dashboard", staff)):
        body = client.get(path, headers=headers).json()
        assert (body["hero_completed"], body["retired_score_excluded_count"]) == (live_count + RETIRED_COUNT, RETIRED_COUNT)
        assert (body["score"]["task_1"]["eligible_count"], body["score"]["task_1"]["mean"]) == (live_count, 4.0)
