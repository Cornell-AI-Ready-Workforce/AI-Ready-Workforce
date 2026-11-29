"""L539: export, dashboard, employer, operator and analytics surfaces meet a stored row of a retired protocol.

An endpoint answers 409 with scoring_protocol_retired, a service raises the error, and a list or export row
keeps its other columns and carries score_status scoring_protocol_retired. An aggregate leaves the retired
score out of its score numbers and counts the session in retired_score_excluded_count (L541). Synthetic data only.
"""

import csv
import io
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from helpers import create_frozen_session, persist_scored_result, steps_score
from research_export_helpers import export_job, research_export_storage  # noqa: F401
from retired_rows import RETIRED, column_value, detail, label, store_retired_score
from sqlalchemy import select, update
from test_agent_bundle_ab import _pair, _write_export
from test_retired_reads_candidate_runs import retired_run as retired_run
from test_ws19_research_exports import _archive, _jsonl
from test_ws23_dashboard import seed_dashboard_attempt
from test_ws23_employee_links import employee_assignment as employee_assignment, upload_employees
from test_ws23_scenarios import scenario_library as scenario_library
from test_ws23_staff_auth import add_staff, bearer, complete

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.entities import ScoreResultModel
from app.repositories.runtime import case_repository, scoring_repository, session_repository
from app.repositories.store import store
from app.schemas.contracts import Interpretation, Report, ReviewQueueItem
from app.schemas.fairness import FairnessSmokeRunCreate
from app.schemas.score_protocols import ScoringProtocolRetiredError
from app.services import fairness
from app.services.agent_bundle_ab import qualify_export_pair, read_verified_export
from app.services.calibration_sample import evaluate_calibration_sample
from app.services.evaluator_conformance_artifacts import (
    _score_row_violation_reasons,
    scan_score_evaluator_conformance_artifacts,
)
from app.services.jobs import process_jobs_until_empty

CODE = "scoring_protocol_retired"


def _refused(response, expected):
    assert response.status_code == 409, response.text
    assert (response.json()["error_code"], response.json()["detail"]) == (CODE, expected)


def _row(rows, session_id, key="session_id"):
    return next(row for row in rows if str(row[key]) == str(session_id))


def test_employer_lists_mark_the_row_and_the_report_detail_answers_409(client, admin_headers, retired_run):
    session_id, protocol = retired_run["session_id"], retired_run["protocol"]
    scoring_repository.save_review_item(ReviewQueueItem(
        session_id=session_id, tenant_id="tenant_a", reason="mandatory_review_policy", created_by="test"))

    recent = _row(client.get("/v1/employer/dashboard", headers=admin_headers).json()["recent_sessions"], session_id, "id")
    assert recent["score_status"] == CODE and recent["status"] == "scored"
    queued = _row(client.get("/v1/employer/review-queue", headers=admin_headers).json()["items"], session_id)
    assert (queued["score_status"], queued["score_out_of_5"], queued["flag_count"]) == (CODE, None, 0)
    reports = client.get("/v1/employer/reports", headers=admin_headers).json()
    listed = _row(reports["items"], session_id)
    assert (listed["score_status"], listed["score_out_of_5"]) == (CODE, None)
    assert listed["candidate_label"] and listed["date"]
    assert (reports["stats"]["median_score_out_of_5"], reports["stats"]["retired_score_excluded_count"]) == (None, 1)
    assert reports["stats"]["total"] == len(reports["items"])
    _refused(client.get(f"/v1/employer/reports/{session_id}", headers=admin_headers), detail(protocol, dump=True))


def test_case_statistics_count_the_retired_session_apart(client, admin_headers, retired_run):
    case_id = case_repository.get_task_family(session_repository.get_session(retired_run["session_id"]).task_family_id).case_id
    listed = _row(client.get("/v1/employer/cases", headers=admin_headers).json()["items"], case_id, "id")
    detail = client.get(f"/v1/employer/cases/{case_id}", headers=admin_headers).json()
    for statistics in (listed, detail):
        assert (statistics["candidate_count"], statistics["median_score_out_of_5"],
                statistics["retired_score_excluded_count"]) == (1, None, 1)


def test_cohort_report_leaves_out_and_counts_a_retired_row(client, admin_headers, retired_run):
    for run_id in (retired_run["run_id"], None):
        response = client.get("/v1/analytics/cohort-report", params={"run_id": run_id} if run_id else {}, headers=admin_headers)
        assert response.status_code == 200, response.text
        assert response.json()["retired_score_excluded_count"] == 1
        assert response.json()["funnel"]["started"] == 1 and response.json()["funnel"]["scored"] == 0


@pytest.mark.usefixtures("research_export_storage")
def test_research_export_rows_keep_ids_and_carry_the_code(client, admin_headers, retired_run):
    session_id, protocol = str(retired_run["session_id"]), retired_run["protocol"]
    url = f"/v1/assessment-runs/{retired_run['run_id']}/research-export/derived"
    with _archive(export_job(client, url, headers=admin_headers)) as archive:
        scores, reports = _jsonl(archive, "records/scores.jsonl"), _jsonl(archive, "records/reports.jsonl")
    score = _row(scores, session_id)
    assert (score["scoring_protocol"], score["score_status"], score["served"]) == (column_value(protocol), CODE, True)
    assert (score["overall_score"], score["dimension_scores"], score["session_record"]) == (None, None, None)
    report = _row(reports, session_id)
    assert (report["payload"], report["score_status"]) == (None, CODE)


def test_dry_run_csv_and_calibration_rows_carry_the_code(client, admin_headers, retired_run):
    session_id = str(retired_run["session_id"])
    body = client.get("/v1/dry-run-metrics/sessions.csv", headers=admin_headers)
    assert body.status_code == 200, body.text
    assert _row(csv.DictReader(io.StringIO(body.text)), session_id)["score_status"] == CODE
    status = evaluate_calibration_sample(store, tenant_id="tenant_a")
    calibrated = _row([row.model_dump() for row in status.session_statuses], session_id)
    assert (calibrated["score_status"], calibrated["human_vs_model_agreement"]) == (CODE, None)


def test_fairness_smoke_run_leaves_the_retired_score_out_and_counts_it(retired_run):
    live = create_frozen_session(status="scored")
    score = steps_score(live.id)
    persist_scored_result(live.id, score, report=Report(
        session_id=live.id, score_result=score, interpretation=Interpretation(summary="Synthetic summary.")))

    run = fairness.create_fairness_smoke_run("tenant_a", FairnessSmokeRunCreate())

    assert run.evidence_refs["analyzed_session_ids"] == [str(live.id)]
    assert (run.summary["sample_size"], run.summary["retired_score_excluded_count"]) == (1, 1)
    assert run.summary["group_metrics"]["overall"]["mean_score"] == round(score.overall_score, 3)
    scoped = fairness.create_fairness_smoke_run(
        "tenant_a", FairnessSmokeRunCreate(scope="session", target_session_id=retired_run["session_id"]))
    assert (scoped.evidence_refs["analyzed_session_ids"], scoped.summary["retired_score_excluded_count"]) == ([], 1)


def test_review_submission_and_export_bundle_answer_409(client, admin_headers, retired_run):
    session_id, protocol = retired_run["session_id"], retired_run["protocol"]
    _refused(client.post(f"/v1/submissions/{session_id}/reviews", headers=admin_headers, json={
        "dimension_scores": [{"name": "Delegation", "weight": 100, "score": 4}], "decision": "approved"}), detail(protocol))
    export_run_id = uuid4()
    scoring_repository.save_export_run(export_run_id, UUID(str(session_id)))
    _refused(client.get(f"/v1/exports/{export_run_id}", headers=admin_headers), detail(protocol, dump=True))


@pytest.mark.parametrize("path", ["/v1/exports", "/v1/evidence-packets"])
def test_session_export_and_evidence_packet_jobs_fail_with_the_code(client, admin_headers, retired_run, path):
    headers = {**admin_headers, "Idempotency-Key": f"retired-{path[4:]}-{label(retired_run['protocol'])}"}
    accepted = client.post(path, headers=headers, json={"session_id": str(retired_run["session_id"])})
    assert accepted.status_code == 202, accepted.text
    process_jobs_until_empty()
    result = client.get(f"/v1/jobs/{accepted.json()['job_id']}/result", headers=admin_headers).json()
    # A job names the code in its error detail, as the score job does for a retired session.
    assert (result["status"], result["result"]["error_code"]) == ("failed_permanent", "validation_error")
    assert result["result"]["error_detail"] == f"{detail(retired_run['protocol'], dump=True)}; error_class=ScoringProtocolRetiredError"


def test_operator_activity_row_carries_the_code(client, operator_headers, retired_run):
    response = client.get("/v1/operator/organizations/tenant_a/activity", headers=operator_headers)
    assert response.status_code == 200, response.text
    row = _row(response.json()["activity"]["recent_sessions"], retired_run["session_id"], "id")
    assert row["score_status"] == CODE and row["last_scored_at"]
    detail = client.get("/v1/operator/organizations/tenant_a", headers=operator_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["usage"]["reports_available"] == 0


@pytest.mark.parametrize("protocol", RETIRED)
def test_org_dashboard_views_leave_out_and_count_a_retired_score(client, operator_headers, employee_assignment, protocol):
    org, assignment = employee_assignment
    now = datetime.now(timezone.utc)
    uploaded = upload_employees(client, operator_headers, org, assignment["scenario_id"], b"email\np0@acme.example\n")
    assert uploaded.status_code == 201, uploaded.text
    with SessionLocal.begin() as db:
        participant = db.scalars(select(AssessmentParticipantModel).where(
            AssessmentParticipantModel.run_id == assignment["run_id"])).one()
        run_id = seed_dashboard_attempt(db, participant, entered=now - timedelta(minutes=30), completed=now)
        db.flush()
        db.execute(update(ScoreResultModel).where(ScoreResultModel.score_run_id == run_id).values(
            scoring_protocol=column_value(protocol)))
    staff = bearer(complete(client, add_staff(client, operator_headers, org)))
    view = f"/v1/operator/organizations/{org['organization_id']}/portal-view/dashboard"
    for path, headers in ((view, operator_headers), ("/v1/org-portal/dashboard", staff)):
        response = client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["hero_completed"], body["retired_score_excluded_count"]) == (1, 1)
        assert body["score"]["task_1"]["eligible_count"] == 0


@pytest.mark.parametrize("protocol", RETIRED)
def test_conformance_scan_leaves_out_a_retired_row_and_its_report(client, protocol):
    session = create_frozen_session(status="scored")
    result_id = store_retired_score(session.id, protocol=protocol)
    with SessionLocal() as db:
        # The row fails the remaining checks, so only the protocol rule keeps it out of the scan.
        assert _score_row_violation_reasons(db.get(ScoreResultModel, result_id))

    scan = scan_score_evaluator_conformance_artifacts(tenant_id="tenant_a")

    assert str(session.id) not in {violation.session_id for violation in scan.violations}
    assert (scan.score_result_count, scan.report_count) == (0, 0)


@pytest.mark.parametrize("protocol", RETIRED)
def test_agent_bundle_qualification_refuses_a_retired_score(tmp_path, protocol):
    raw, derived, raw_sha, _ = _pair(tmp_path)
    records = read_verified_export(derived, expected_kind="derived").records
    records["scores"][0].pop("scoring_protocol")
    # The None kind is a score record without the scoring_protocol key.
    records["scores"][0] |= {} if protocol is None else {"scoring_protocol": protocol}
    retired = tmp_path / "retired-derived.zip"
    retired_sha = _write_export(retired, kind="derived", run_id="run-1", rows=records)

    with pytest.raises(ScoringProtocolRetiredError, match=f"^{detail(protocol, dump=True)}$"):
        qualify_export_pair(raw, retired, raw_archive_sha256=raw_sha, derived_archive_sha256=retired_sha,
                            completed_at="2026-08-29T12:10:00+00:00")
