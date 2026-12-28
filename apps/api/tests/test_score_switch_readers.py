"""Staff readers resolve the same served result without lab provenance."""

import csv
import io
import json
from dataclasses import asdict
from uuid import UUID, uuid4

import pytest

from app.repositories.runtime import scoring_repository
from app.schemas.contracts import ReviewQueueItem
from app.services import assessment_runs, cohort_report, dry_run_metrics, employer_read_models
from app.services.evaluator_conformance_artifacts import scan_score_evaluator_conformance_artifacts
from app.services.exporting import build_export
from app.db.session import SessionLocal
from app.services.platform_operator_exports import read_tenant_candidate_data
from test_retired_copies_exports import _rows
from test_score_switch import ORIGINAL, imported_pair, switch
from test_score_version_import import registered_tenant  # noqa: F401


@pytest.fixture
def promoted(client, operator_headers, monkeypatch):
    first, second, run_id, chunk = imported_pair(client, operator_headers, monkeypatch)
    for session in (first, second):
        scoring_repository.save_review_item(ReviewQueueItem(session_id=session.id, tenant_id="tenant_a",
                                                           reason="mandatory_review_policy", created_by="test"))
    response = switch(client, operator_headers, chunk)
    assert response.status_code == 200, response.text
    return first, second, run_id


def test_promoted_summary_rejects_a_real_prior_run_from_another_session(promoted):
    from contextlib import nullcontext

    from app.models.score_promotions import ScorePromotionModel
    from app.repositories.serving_report_reads import current_serving_reports
    from app.repositories.sql_store import ScoreServingIntegrityError

    first, second, _ = promoted
    with SessionLocal() as db:
        own = db.get(ScorePromotionModel, str(first.id))
        other = db.get(ScorePromotionModel, str(second.id))
        assert own.tenant_id == other.tenant_id == "tenant_a"
        # Both foreign keys are valid, but the original timestamp belongs to another session.
        own.prior_run_id = other.prior_run_id
        db.flush()
        with pytest.raises(ScoreServingIntegrityError, match="score_switch_prior_result_missing"):
            current_serving_reports(lambda: nullcontext(db), [first.id], tenant_id="tenant_a")


def test_batch_score_read_keeps_one_snapshot_when_a_promotion_is_reversed(
    client, promoted, operator_headers, monkeypatch,
):
    from app.repositories import score_promotion_reads
    from app.repositories.store import store

    first, second, _ = promoted
    session_ids = {str(first.id), str(second.id)}
    serving_score_payload = score_promotion_reads.serving_score_payload
    reversed_once = []

    def reverse_first(db, result, payload):
        if not reversed_once:
            response = client.post(
                "/v1/operator/organizations/tenant_a/score-versions/reverse", params={"dry_run": False},
                json={"session_ids": sorted(session_ids)}, headers=operator_headers,
            )
            assert response.status_code == 200, response.text
            reversed_once.append(True)
        return serving_score_payload(db, result, payload)

    monkeypatch.setattr(score_promotion_reads, "serving_score_payload", reverse_first)
    scores = [payload["overall_score"] for _, payload in store.current_score_results(session_ids, tenant_id="tenant_a")]
    assert scores == [0.8, 0.8]


def no_marker(value):
    body = json.dumps(value, default=str).lower()
    assert all(marker not in body for marker in ("lab_import", "lab-run-1", "refresh", "old score hidden"))


@pytest.mark.parametrize("reader", ["report", "report_summary", "employer_detail", "reports_index", "review_queue",
                                   "dashboard", "participant_list", "csv", "cohort", "dry_run_metrics",
                                   "conformance", "score", "score_summaries", "export_bundle", "staff_export"])
def test_staff_reader_shows_the_promoted_score(client, admin_headers, promoted, reader):
    first, _, run_id = promoted
    sid = str(first.id)
    if reader in {"report", "report_summary", "employer_detail"}:
        path = {"report": f"/v1/reports/{sid}", "report_summary": f"/v1/reports/{sid}/summary",
                "employer_detail": f"/v1/employer/reports/{sid}"}[reader]
        response = client.get(path, headers=admin_headers)
        assert response.status_code == 200, response.text
        value = response.json()
        score = value["score_result"] if reader == "report" else value["summary"] if reader == "employer_detail" else value
        assert score["overall_score"] == 0.8
        date = score["scored_at"] if reader == "report" else score["last_scored_at"]
        assert date.replace("Z", "+00:00") == ORIGINAL.isoformat()
    elif reader == "reports_index":
        value = employer_read_models.reports_index("tenant_a").model_dump(mode="json")
        row = next(row for row in value["items"] if row["session_id"] == sid)
        assert row["score_out_of_5"] == 4 and row["score_status"] is None
    elif reader == "review_queue":
        value = employer_read_models.review_queue("tenant_a").model_dump(mode="json")
        row = next(row for row in value["items"] if row["session_id"] == sid)
        assert row["score_out_of_5"] == 4 and row["score_status"] is None
    elif reader == "dashboard":
        value = employer_read_models.dashboard("tenant_a").model_dump(mode="json")
        row = next(row for row in value["recent_sessions"] if row["id"] == sid)
        assert row["score_status"] is None and row["last_scored_at"].replace("Z", "+00:00") == ORIGINAL.isoformat()
    elif reader == "participant_list":
        value = assessment_runs.get_assessment_dashboard(run_id=UUID(run_id), tenant_id="tenant_a").model_dump(mode="json")
        row = next(row for row in value["participants"] if row["session_id"] == sid)
        assert row["overall_score"] == 0.8 and row["score_status"] is None
        assert row["scored_at"].replace("Z", "+00:00") == ORIGINAL.isoformat()
    elif reader == "csv":
        body = assessment_runs.assessment_run_export_csv(run_id=UUID(run_id), tenant_id="tenant_a")
        value = list(csv.DictReader(io.StringIO(body)))
        row = next(row for row in value if row["session_id"] == sid)
        assert row["scoring_protocol"] == "steps_v1" and row["task1_discernment_level"] == "4"
        assert row["scored_at"] == ORIGINAL.isoformat()
    elif reader == "cohort":
        value = cohort_report.build_cohort_report("tenant_a", run_id).response.model_dump(mode="json")
        assert value["retired_score_excluded_count"] == 0 and value["funnel"]["scored"] == 1
    elif reader == "dry_run_metrics":
        value = [asdict(row) for row in dry_run_metrics.compute_session_metrics("tenant_a")]
        assert next(row for row in value if str(row["session_id"]) == sid)["overall_score"] == 0.8
    elif reader == "conformance":
        value = scan_score_evaluator_conformance_artifacts(tenant_id="tenant_a")
        assert value.score_result_count == 2 and not value.violations
    elif reader == "score":
        value = scoring_repository.get_score(first.id).model_dump(mode="json")
        assert value["overall_score"] == 0.8
        assert value["session_record"]["lab_run_id"] is None
    elif reader == "score_summaries":
        value = scoring_repository.get_reports([first.id], tenant_id="tenant_a")[first.id].model_dump(mode="json")
        assert value["score_result"]["overall_score"] == 0.8
    else:
        export_id = uuid4()
        if reader == "staff_export":
            scoring_repository.save_export_run(export_id, first.id)
            response = client.get(f"/v1/exports/{export_id}", headers=admin_headers)
            assert response.status_code == 200, response.text
            value = response.json()
        else:
            value = build_export(export_id, scoring_repository.get_report(first.id)).model_dump(mode="json", by_alias=True)
        assert value["json"]["score_result"]["overall_score"] == 0.8
    no_marker(value)


def test_research_serving_row_and_candidate_archive_present_live_provenance(promoted):
    from app.services.research_exports import _report_records

    first, second, _ = promoted
    with SessionLocal() as db:
        records = _report_records(db, tenant_id="tenant_a", session_ids=[str(first.id), str(second.id)])
    served = [row for row in records["scores"] if row["served"]]
    assert len(served) == 2
    assert all(row["overall_score"]["raw_0_1"] == 0.8 and row["run_mode"] == "live" for row in served)
    assert all(row["scored_at"] == ORIGINAL and row["session_record"]["lab_run_id"] is None for row in served)
    no_marker(served)
    assert len(records["scores"]) == len(records["score_runs"]) == 2
    files = read_tenant_candidate_data("tenant_a")
    runs, scores = _rows(files, "score_runs"), _rows(files, "score_results")
    current = [row for row in runs.values() if row["is_current"]]
    assert len(current) == 2 and all(row["mode"] == "live" for row in current)
    assert all(row["created_at"] == ORIGINAL.isoformat() for row in current)
    live_ids = {row["id"] for row in current}
    live = [row for row in scores.values() if row["score_run_id"] in live_ids]
    assert all(row["session_record"]["lab_run_id"] is None and row["scored_at"] == ORIGINAL.isoformat() for row in live)
    no_marker(live)


def test_join_readers_use_the_promoted_report_pointer(client, admin_headers, reviewer_headers, operator_headers, promoted):
    from app.schemas.fairness import FairnessSmokeRunCreate
    from app.services import fairness
    from test_retired_staff_reads import _review

    first, second, _ = promoted
    smoke = fairness.create_fairness_smoke_run("tenant_a", FairnessSmokeRunCreate())
    assert set(smoke.evidence_refs["analyzed_session_ids"]) == {str(first.id), str(second.id)}
    assert smoke.summary["group_metrics"]["overall"]["mean_score"] == 0.8
    for session in (first, second):
        _review(session.id, "hiring_specialist_1")
    profile = client.get("/v1/employer/reviewers/hiring_specialist_1", headers=reviewer_headers)
    assert profile.status_code == 200, profile.text
    assert profile.json()["retired_score_excluded_count"] == 0
    assert [(row["n"], row["delta_numeric"]) for row in profile.json()["dim_bias"]] == [(2, -1.0)]
    operator = client.get("/v1/operator/organizations/tenant_a", headers=operator_headers)
    assert operator.status_code == 200 and operator.json()["usage"]["reports_available"] == 2
    no_marker(smoke.model_dump(mode="json"))


def test_export_job_adapter_builds_the_promoted_bundle(monkeypatch, promoted):
    from app.models.jobs import JobRunModel
    from app.services import evaluation_jobs

    first, _, _ = promoted
    monkeypatch.setattr(evaluation_jobs, "persist_export_bundle", lambda *args: [])
    result = evaluation_jobs._handle_export_session(JobRunModel(tenant_id="tenant_a", request_payload={"session_id": str(first.id)}))
    assert result["json"]["score_result"]["overall_score"] == 0.8
    no_marker(result)
