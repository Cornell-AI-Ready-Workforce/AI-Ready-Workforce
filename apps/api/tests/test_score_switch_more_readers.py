"""Joined staff reads, polling, evidence and organization projections use the serving score."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import CalibrationScoreModel, SubmissionReviewModel
from app.repositories.runtime import scoring_repository
from test_retired_staff_reads import _review
from test_retired_mixed_statistics import _receipt
from test_score_switch import imported_pair, switch
from test_score_switch_readers import promoted as promoted
from test_score_switch_readers import no_marker
from test_score_version_import import registered_tenant  # noqa: F401


@pytest.mark.parametrize("mode", ["assisted_review", "assisted_adjudication", "blind_calibration"])
def test_submission_reader_uses_promoted_levels_and_keeps_blind_mode(client, admin_headers, promoted, mode):
    first, _, _ = promoted
    for reviewer in ("rater_1", "rater_2"):
        _review(first.id, reviewer)
    with SessionLocal.begin() as db:
        for review in db.scalars(select(SubmissionReviewModel).where(SubmissionReviewModel.session_id == str(first.id))):
            review.blindness_receipt = _receipt(review.id)
    response = client.get(f"/v1/submissions/{first.id}", params={"review_mode": mode}, headers=admin_headers)
    assert response.status_code == 200, response.text
    expected = None if mode == "blind_calibration" else 4.0
    assert response.json()["ai_score"] == expected
    no_marker(response.json())


def calibration_rows(session_id):
    from app.services.calibration_records import ensure_default_cohort

    ensure_default_cohort("tenant_a")
    for reviewer in ("rater_1", "rater_2"):
        _review(session_id, reviewer)
    with SessionLocal.begin() as db:
        reviews = db.scalars(select(SubmissionReviewModel).where(SubmissionReviewModel.session_id == str(session_id))).all()
        for review in reviews:
            review.dimension_scores = [{"name": "discernment", "weight": 100, "score": 3.0}]
            review.blindness_receipt = _receipt(review.id)
            db.add(CalibrationScoreModel(id=str(uuid4()), tenant_id="tenant_a", cohort_id="default",
                session_id=str(session_id), review_id=review.id, reviewer_id=review.reviewer_id,
                review_mode="blind_calibration", blindness_receipt=_receipt(review.id),
                dimension_scores=review.dimension_scores, composite_score=review.composite_score))


def test_calibration_comparison_uses_the_promoted_report(client, admin_headers, promoted):
    first, _, _ = promoted
    calibration_rows(first.id)
    response = client.get("/v1/calibration/assessment-sample-status", headers=admin_headers,
                          params={"min_sessions": 1, "min_raters_per_session": 2})
    assert response.status_code == 200, response.text
    row = next(row for row in response.json()["session_statuses"] if row["session_id"] == str(first.id))
    assert row["human_vs_model_agreement"] == 0.75 and row["hvm_compared_dimensions"] == 1
    assert row["score_status"] is None
    no_marker(response.json())


def test_evidence_packet_uses_the_promoted_result(promoted):
    from app.services.evidence_packets import build_evidence_packet, get_evidence_packet

    first, _, _ = promoted
    calibration_rows(first.id)
    packet = build_evidence_packet(first.id, "tenant_a")
    assert packet.score["overall_score"] == 0.8
    assert packet.score["dimension_scores"] == dict.fromkeys(("delegation", "description", "discernment", "diligence"), 0.8)
    assert packet.continuity_ids.score_result_id == scoring_repository.get_score(first.id).id
    assert get_evidence_packet(packet.packet_id, "tenant_a").score["overall_score"] == 0.8
    no_marker(packet.score)


def test_poll_version_changes_on_promote_and_reverse(client, operator_headers, monkeypatch):
    from app.repositories.post_submit_poll import post_submit_poll_version

    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    def version():
        return post_submit_poll_version(str(first.id), tenant_id="tenant_a", candidate_id=None, endpoint="debrief")
    before = version()
    assert before is not None
    assert switch(client, operator_headers, chunk).status_code == 200
    during = version()
    assert during is not None and during != before
    assert switch(client, operator_headers, chunk, reverse=True).status_code == 200
    assert version() not in (None, before, during)


def test_completion_probe_does_not_count_promotion(client, operator_headers, admin_headers, monkeypatch):
    _, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    path = "/v1/analytics/score-completions"
    before = client.get(path, headers=operator_headers)
    assert before.status_code == 200, before.text
    assert switch(client, operator_headers, chunk).status_code == 200
    after = client.get(path, headers=operator_headers)
    assert after.status_code == 200 and after.json() == before.json()


@pytest.mark.parametrize("duplicate", [False, True])
def test_organization_dashboard_sql_reads_promoted_dimension_levels(promoted, duplicate):
    from app.models.assessments import AssessmentParticipantModel, EmployeeLinkModel, EmployeeUploadBatchModel, ScenarioAssignmentModel
    from app.models.score_reports import ScoreResultModel
    from app.models.score_runs import ScoreRunModel
    from app.services.org_dashboard import employee_population

    first, _, run_id = promoted
    scenario, assignment, batch = (str(uuid4()) for _ in range(3))
    with SessionLocal.begin() as db:
        db.add(ScenarioAssignmentModel(id=assignment, tenant_id="tenant_a", scenario_id=scenario,
            scenario_slug="switch", scenario_name="Switch", source_version=1, task_family_id=str(first.task_family_id),
            run_id=run_id, task_count=2, assigned_by="test", idempotency_key="switch"))
        db.flush()
        db.add(EmployeeUploadBatchModel(id=batch, tenant_id="tenant_a", assignment_id=assignment, scenario_id=scenario,
            scenario_name="Switch", run_id=run_id, file_name="staff.csv", uploaded_by="test", links_issued=1,
            skipped_duplicate_count=0, skipped_other_domain_count=0, idempotency_key="switch", request_hash="a" * 64))
        db.flush()
        participant = db.scalar(select(AssessmentParticipantModel).where(AssessmentParticipantModel.session_id == str(first.id)))
        db.add(EmployeeLinkModel(participant_id=participant.id, tenant_id="tenant_a", batch_id=batch,
                                  email="p@example.test", row_number=1))
        if duplicate:
            current = db.scalars(select(ScoreResultModel).join(
                ScoreRunModel, ScoreRunModel.id == ScoreResultModel.score_run_id
            ).where(ScoreResultModel.session_id == str(first.id), ScoreRunModel.is_current.is_(True))).one()
            values = {c.name: getattr(current, c.name) for c in ScoreResultModel.__table__.columns}
            db.add(ScoreResultModel(**{**values, "id": "00000000-0000-0000-0000-000000000001",
                                      "dimension_scores": {"diligence": .2}}))
    with SessionLocal() as db:
        rows = employee_population(db, "tenant_a")
    assert len(rows) == 1
    levels = dict.fromkeys(("delegation", "description", "discernment", "diligence"), 4)
    assert rows[0].task_1 == ({"diligence": 1} if duplicate else levels)
    assert rows[0].task_2 == levels
    assert rows[0].retired_sessions == 0


def test_human_review_and_override_analytics_read_the_promoted_score(client, admin_headers, promoted):
    from app.models.entities import AnalyticsReviewOverrideModel

    first, _, _ = promoted
    response = client.put(f"/v1/reports/{first.id}/human-review", headers=admin_headers,
        json={"notes_markdown": "Synthetic review.", "override_overall_score": 0.7})
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        direction = db.scalar(select(AnalyticsReviewOverrideModel.override_direction))
    assert direction == "down"
    no_marker(response.json())


def test_interpretation_job_admission_uses_the_promoted_score(client, admin_headers, promoted):
    from app.models.jobs import JobRunModel

    first, _, _ = promoted
    response = client.post(f"/v1/reports/{first.id}/interpret", json={},
        headers={**admin_headers, "Idempotency-Key": "switch-interpretation"})
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        job = db.get(JobRunModel, response.json()["job_id"])
        assert job.job_type == "interpretation_generate" and job.target_id == str(first.id)


def test_memory_digest_reads_new_triggers_and_second_attempt_delta_reads_both_scores(client, admin_headers, promoted):
    from app.services.memory import session_digest_service

    first, second, _ = promoted
    digest = session_digest_service.refresh(first.id, tenant_id="tenant_a", force=True)
    assert digest.facts_json["trigger_codes"] == []
    response = client.get(f"/v1/employer/reports/{second.id}", headers=admin_headers)
    assert response.status_code == 200 and response.json()["evidence_summary"]["attempt_2_delta_count"] == 1
    no_marker(digest.model_dump(mode="json"))


def test_operator_activity_keeps_original_score_dates(client, operator_headers, promoted):
    from test_score_switch import ORIGINAL

    first, _, _ = promoted
    response = client.get("/v1/operator/organizations/tenant_a/activity", headers=operator_headers)
    assert response.status_code == 200, response.text
    row = next(row for row in response.json()["activity"]["recent_sessions"] if row["id"] == str(first.id))
    assert row["last_scored_at"].replace("Z", "+00:00") == ORIGINAL.isoformat()
    assert row["score_status"] is None
    no_marker(response.json())
