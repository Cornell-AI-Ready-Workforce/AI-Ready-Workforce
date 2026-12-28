"""Serving a stored Study 1 version is separate from importing it."""

from datetime import datetime, timezone
from uuid import UUID

import pytest
from sqlalchemy import select, text

from app.db.session import SessionLocal
from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
from app.models.sessions import SessionModel
from app.models.score_promotions import ScorePromotionModel
from app.repositories.runtime import scoring_repository
from app.services.recovery_day_v3 import recovery_day_v3_pins
from retired_rows import MOVES, freeze_retired_protocol
from test_score_version_import import TENANT, bundle, entry, post, registered_tenant  # noqa: F401
from test_score_version_serving import served_pair

ORIGINAL = datetime(2026, 10, 12, 12, tzinfo=timezone.utc)


def imported_pair(client, operator_headers, monkeypatch):
    from test_score_protocols import dimension

    first, second, run_id = served_pair(monkeypatch)
    for session in (first, second):
        freeze_retired_protocol(session.id, protocol=MOVES)
    with SessionLocal.begin() as db:
        from app.models.assessments import AssessmentRunModel

        db.get(AssessmentRunModel, run_id).attempt_keys = ["task1", "task2"]
        for row in db.scalars(select(ScoreRunModel)):
            row.created_at = ORIGINAL
        for row in db.scalars(select(ScoreResultModel)):
            row.scored_at = ORIGINAL
            row.objective_metrics = {"query_error_rate": 0.0, "ai_prompt_count": 2, "policy_violation_count": 0}
        for row in db.scalars(select(ReportModel)):
            row.created_at = row.updated_at = ORIGINAL
    dimensions = {key: dimension(level=4) for key in ("delegation", "description", "diligence", "discernment")}
    chunk = bundle([entry(first.id, dimensions=dimensions), entry(second.id, task=2, dimensions=dimensions)],
                   [str(first.task_family_id)])
    chunk["version_label"] = "recovery_day_v3"
    chunk["pins"] |= recovery_day_v3_pins()
    response = post(client, operator_headers, chunk)
    assert response.status_code == 200, response.text
    return first, second, run_id, chunk


def switch(client, headers, chunk, *, dry_run=False, reverse=False):
    body = {"session_ids": [row["session_id"] for row in chunk["sessions"]]}
    if not reverse:
        body |= {"version_label": chunk["version_label"], "family_ids": chunk["family_ids"]}
    return client.post(
        f"/v1/operator/organizations/{TENANT}/score-versions/{'reverse' if reverse else 'promote'}",
        params={"dry_run": dry_run}, json=body, headers=headers,
    )


def test_v3_import_keeps_original_dates_and_never_serves(client, operator_headers, monkeypatch):
    first, second, _, _ = imported_pair(client, operator_headers, monkeypatch)
    with SessionLocal() as db:
        runs = db.scalars(select(ScoreRunModel)).all()
        results = db.scalars(select(ScoreResultModel)).all()
    assert len(runs) == len(results) == 4
    assert all(row.created_at == ORIGINAL for row in runs)
    assert all(row.scored_at == ORIGINAL for row in results)
    assert {row.session_id for row in runs if row.is_current} == {str(first.id), str(second.id)}
    assert all(not row.is_current for row in runs if row.mode == "lab_import")


def test_promote_dry_run_leaves_all_rows_unchanged(client, operator_headers, monkeypatch):
    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    before = rows_bytes(*UNCHANGED, "reports", "employer_session_views", "score_promotions", "platform_operator_audit_logs")
    with SessionLocal() as db:
        current = db.scalar(select(ScoreRunModel.id).where(ScoreRunModel.session_id == str(first.id),
                                                          ScoreRunModel.is_current))
        session = db.get(SessionModel, str(first.id)).status
    response = switch(client, operator_headers, chunk, dry_run=True)
    assert response.status_code == 200, response.text
    assert response.json()["count"] == 2
    assert rows_bytes(*before) == before
    with SessionLocal() as db:
        assert db.get(ScoreRunModel, current).is_current
        assert db.get(SessionModel, str(first.id)).status == session


def rows_bytes(*tables):
    with SessionLocal() as db:
        return {name: db.execute(text(f"SELECT row_to_json(t)::text FROM {name} t ORDER BY row_to_json(t)::text")).scalars().all()
                for name in tables}


UNCHANGED = ("sessions", "assessment_participants", "event_logs", "job_runs", "job_attempts",
             "analytics_score_completions", "analytics_delivery_events", "email_deliveries", "score_results", "llm_call_records")


def test_promote_then_reverse_restores_rows_byte_for_byte(client, operator_headers, monkeypatch):
    from app.models.entities import EmployerSessionViewModel
    first, second, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    with SessionLocal.begin() as db:
        db.add(EmployerSessionViewModel(session_id=str(first.id), tenant_id=TENANT,
            payload={"session_id": str(first.id), "score": 60, "candidate_label": "Synthetic"},
            projection_version="1.0.0", created_at=ORIGINAL, updated_at=ORIGINAL))
    original = rows_bytes("reports", "employer_session_views", "score_runs", *UNCHANGED)
    response = switch(client, operator_headers, chunk)
    assert response.status_code == 200, response.text
    assert rows_bytes(*UNCHANGED) == {name: original[name] for name in UNCHANGED}
    for session in (first, second):
        score = scoring_repository.get_score(session.id)
        report = scoring_repository.get_report(session.id)
        assert score.id == report.score_result.id
        assert score.overall_score == 0.8
        assert score.session_record.lab_run_id is None
        assert score.scored_at == ORIGINAL
    dry = switch(client, operator_headers, chunk, dry_run=True, reverse=True)
    assert dry.status_code == 200, dry.text
    response = switch(client, operator_headers, chunk, reverse=True)
    assert response.status_code == 200, response.text
    assert rows_bytes(*original) == original
    with SessionLocal() as db:
        assert db.scalar(select(ScorePromotionModel)) is None


def test_reverse_restores_a_saved_view_that_was_removed(client, operator_headers, monkeypatch):
    from app.models.entities import EmployerSessionViewModel
    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    with SessionLocal.begin() as db:
        db.add(EmployerSessionViewModel(session_id=str(first.id), tenant_id=TENANT,
            payload={"score": 60}, projection_version="1.0.0", created_at=ORIGINAL, updated_at=ORIGINAL))
    original = rows_bytes("employer_session_views")
    assert switch(client, operator_headers, chunk).status_code == 200
    with SessionLocal.begin() as db:
        db.delete(db.get(EmployerSessionViewModel, str(first.id)))
    assert switch(client, operator_headers, chunk, reverse=True).status_code == 200
    assert rows_bytes(*original) == original


def test_current_score_read_keeps_one_snapshot_during_reverse(client, operator_headers, monkeypatch):
    from sqlalchemy import event
    from app.db.session import engine
    from app.schemas.score_protocols import ScoringProtocolRetiredError

    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    assert switch(client, operator_headers, chunk).status_code == 200
    reversed_during_read = []
    def reverse_after_result_select(conn, cursor, statement, parameters, context, executemany):
        if not reversed_during_read and "SELECT score_results.id" in statement and "LEFT OUTER JOIN score_runs" in statement:
            reversed_during_read.append(True)
            response = switch(client, operator_headers, chunk, reverse=True)
            assert response.status_code == 200, response.text
    event.listen(engine, "after_cursor_execute", reverse_after_result_select)
    try:
        score = scoring_repository.get_score(first.id)
    finally:
        event.remove(engine, "after_cursor_execute", reverse_after_result_select)
    assert reversed_during_read == [True]
    assert score.overall_score == 0.8 and score.session_record.lab_run_id is None
    with pytest.raises(ScoringProtocolRetiredError):
        scoring_repository.get_score(first.id)


@pytest.mark.parametrize("page", ["debrief", "self-assessment", "self-reflection"])
def test_candidate_page_keeps_its_frozen_protocol_refusal(client, operator_headers, monkeypatch, page):
    from app.core.security import issue_access_token

    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    token = issue_access_token(role="candidate", user_id=first.candidate_id, organization_id=TENANT)
    headers = {"Authorization": f"Bearer {token.access_token}"}
    path = f"/v1/assessment-sessions/{first.id}/{page}"
    before = client.get(path, headers=headers)
    assert before.status_code == 409, before.text
    assert switch(client, operator_headers, chunk).status_code == 200
    after = client.get(path, headers=headers)
    assert after.status_code == 409, after.text
    assert after.json()["error_code"] == before.json()["error_code"] == "scoring_protocol_retired"


def test_reaction_refuses_after_promote_without_writing(client, operator_headers, monkeypatch):
    from app.services.assessment_runs import record_feedback_reaction
    from app.schemas.score_protocols import ScoringProtocolRetiredError

    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    assert switch(client, operator_headers, chunk).status_code == 200
    before = rows_bytes(*UNCHANGED)
    with pytest.raises(ScoringProtocolRetiredError, match="scoring_protocol_retired:moves_v1"):
        record_feedback_reaction(session_id=first.id, tenant_id=TENANT,
                                 candidate_id=first.candidate_id, usefulness="useful")
    assert rows_bytes(*UNCHANGED) == before


def test_promote_never_enters_score_completion_or_bonus_paths(client, operator_headers, monkeypatch):
    from app.services import assessment_bonus, score_job_reports
    from app.repositories.sql_store import SQLStore

    _, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    def forbidden(*args, **kwargs):
        pytest.fail("Promotion entered a score completion or bonus path")
    for name in ("persist_score_report", "complete_score_session"):
        monkeypatch.setattr(score_job_reports, name, forbidden)
    monkeypatch.setattr(SQLStore, "finalize_score_attempt", forbidden)
    monkeypatch.setattr(assessment_bonus, "improvement_bonus_earned", forbidden)
    assert switch(client, operator_headers, chunk).status_code == 200


def test_served_feedback_content_and_receipt_keep_the_original_run(client, operator_headers, monkeypatch):
    from helpers import steps_score
    from app.services.feedback_instances import first_served_feedback, serve_feedback_instance
    from app.schemas.score_protocols import ScoringProtocolRetiredError
    from app.models.events import EventLogModel

    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    with SessionLocal() as db:
        old_run = db.scalar(select(ScoreRunModel.id).where(ScoreRunModel.session_id == str(first.id), ScoreRunModel.is_current))
    score = steps_score(first.id).model_copy(update={"score_run_id": UUID(old_run)})
    serve_feedback_instance(session_id=first.id, tenant_id=TENANT, score=score, feedback_condition="ai_feedback",
                            content={"text": "RETIRED_TEXT", "debrief": {"scoring_protocol": MOVES}})
    with pytest.raises(ScoringProtocolRetiredError, match="scoring_protocol_retired:moves_v1"):
        first_served_feedback(session_id=first.id, tenant_id=TENANT)
    saved = rows_bytes("sessions", "event_logs", "score_results")
    assert switch(client, operator_headers, chunk).status_code == 200
    with pytest.raises(ScoringProtocolRetiredError, match="scoring_protocol_retired:moves_v1"):
        first_served_feedback(session_id=first.id, tenant_id=TENANT)
    with SessionLocal() as db:
        receipt = db.scalar(select(EventLogModel).where(EventLogModel.session_id == str(first.id),
                                                        EventLogModel.event_type == "feedback_instance_served"))
        assert receipt.payload["score_run_id"] == old_run
    assert rows_bytes(*saved) == saved


def test_assistant_feedback_keeps_its_candidate_refusal_and_writes_nothing(client, operator_headers, monkeypatch):
    from app.core.security import issue_access_token

    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    token = issue_access_token(role="candidate", user_id=first.candidate_id, organization_id=TENANT)
    headers = {"Authorization": f"Bearer {token.access_token}"}
    path = f"/v1/sessions/{first.id}/assistant/feedback"
    before = client.post(path, json={"helpful": True}, headers=headers)
    assert before.status_code == 409, before.text
    assert switch(client, operator_headers, chunk).status_code == 200
    saved = rows_bytes("sessions", "event_logs", "assistant_feedback", "session_memory_digests")
    after = client.post(path, json={"helpful": True}, headers=headers)
    assert after.status_code == 409 and after.json()["error_code"] == "scoring_protocol_retired"
    assert rows_bytes(*saved) == saved


def test_promote_with_oversized_request_id_records_success(client, operator_headers, monkeypatch):
    from app.models.events import PlatformOperatorAuditLogModel

    _, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    response = switch(client, {**operator_headers, "X-Request-Id": "x" * 300}, chunk)
    assert response.status_code == 200, response.text
    request_id = response.headers["X-Request-Id"]
    assert UUID(request_id).version == 4
    with SessionLocal() as db:
        audit = db.scalars(select(PlatformOperatorAuditLogModel).where(
            PlatformOperatorAuditLogModel.request_id == request_id,
            PlatformOperatorAuditLogModel.action == f"operator_score_version_promote:{chunk['version_label']}:2",
        )).one()
        assert audit.target_tenant_id == TENANT
        assert audit.outcome == "success"
