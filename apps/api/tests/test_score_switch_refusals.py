"""Each switch refusal is explicit and leaves the entire chunk untouched."""

from uuid import uuid4

import pytest
from sqlalchemy import inspect, select

from app.db.session import SessionLocal
from app.models.entities import ReportModel, ScoreRunModel
from app.models.assessments import AssessmentParticipantModel
from app.models.entities import ScoreResultModel
from app.models.jobs import JobRunModel
from app.models.sessions import SessionModel
from app.services.score_version_import import PIN_CODES
from app.services.recovery_day_v3 import recovery_day_v3_pins
from test_score_switch import imported_pair, rows_bytes, switch
from test_score_version_import import bundle, entry, frozen_unit, post, registered_tenant, served_session  # noqa: F401


def test_valid_v3_import_dry_run_writes_nothing(client, operator_headers):
    sid, family = served_session()
    chunk = bundle([entry(sid)], [family], version_label="recovery_day_v3")
    chunk["pins"] |= recovery_day_v3_pins()
    before = rows_bytes("sessions", "assessment_participants", "score_runs", "score_results", "reports", "event_logs")
    response = post(client, operator_headers, chunk, dry_run=True)
    assert response.status_code == 200 and response.json()["counts"]["new"] == 1
    assert rows_bytes(*before) == before


@pytest.mark.parametrize("pin,code", PIN_CODES.items())
def test_v3_import_refuses_each_wrong_pin_without_writes(client, operator_headers, pin, code):
    sid, family = served_session()
    chunk = bundle([entry(sid)], [family], version_label="recovery_day_v3")
    chunk["pins"] |= recovery_day_v3_pins()
    chunk["pins"][pin] = "0" * 64
    before = rows_bytes("score_runs", "score_results")
    for dry_run in (True, False):
        response = post(client, operator_headers, chunk, dry_run=dry_run)
        assert response.status_code == 422, response.text
        assert response.json()["error_code"] == code
    assert rows_bytes(*before) == before


@pytest.mark.parametrize("problem,code", [
    ("preview", "score_switch_session_preview"),
    ("participant_preview", "score_switch_session_preview"),
    ("family", "score_switch_family_not_allowed"),
    ("version", "score_switch_version_count_invalid"),
    ("job", "score_switch_score_job_active"),
    ("job_running", "score_switch_score_job_active"),
    ("job_retrying", "score_switch_score_job_active"),
    ("multiple_versions", "score_switch_version_count_invalid"),
    ("report", "score_switch_report_mismatch"),
    ("unknown", "score_version_label_unknown"),
    ("v1", "score_version_label_unknown"),
    ("frozen_unit", "score_version_scenario_unsupported"),
    ("duplicate", "score_switch_session_duplicate"),
    ("missing", "score_switch_session_not_found"),
    ("participant", "score_switch_participant_missing"),
    ("current", "score_switch_current_run_invalid"),
    ("protocol", "score_switch_prior_protocol_invalid"),
    ("stored_label", "score_switch_version_label_mismatch"),
    ("stored_pins", "score_switch_version_pins_mismatch"),
])
def test_refused_chunk_has_no_partial_promotion(client, operator_headers, monkeypatch, problem, code):
    _, second, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    with SessionLocal.begin() as db:
        if problem == "preview":
            db.get(SessionModel, str(second.id)).is_preview = True
        elif problem == "frozen_unit":
            row = db.get(SessionModel, str(second.id))
            row.instrument_snapshot = {**row.instrument_snapshot, "scoring_unit": frozen_unit("other_case_v1")}
        elif problem == "participant_preview":
            db.scalar(select(AssessmentParticipantModel).where(AssessmentParticipantModel.session_id == str(second.id))).is_preview = True
        elif problem == "version":
            row = db.scalar(select(ScoreRunModel).where(ScoreRunModel.session_id == str(second.id),
                                                        ScoreRunModel.mode == "lab_import"))
            row.status = "failed"
        elif problem.startswith("job"):
            db.add(JobRunModel(id=str(uuid4()), tenant_id="tenant_a", created_by="test", job_type="score", target_type="session",
                               target_id=str(second.id), status="pending" if problem == "job" else problem[4:], request_payload={}))
        elif problem == "multiple_versions":
            run = db.scalar(select(ScoreRunModel).where(ScoreRunModel.session_id == str(second.id), ScoreRunModel.mode == "lab_import"))
            result = db.scalar(select(ScoreResultModel).where(ScoreResultModel.score_run_id == run.id))
            run_id = str(uuid4())
            db.add(ScoreRunModel(**{**{attr.key: getattr(run, attr.key) for attr in inspect(ScoreRunModel).column_attrs}, "id": run_id}))
            db.flush()
            db.add(ScoreResultModel(**{**{attr.key: getattr(result, attr.key) for attr in inspect(ScoreResultModel).column_attrs},
                                       "id": str(uuid4()), "score_run_id": run_id}))
        elif problem == "report":
            db.delete(db.get(ReportModel, str(second.id)))
        elif problem == "participant":
            db.delete(db.scalar(select(AssessmentParticipantModel).where(AssessmentParticipantModel.session_id == str(second.id))))
        elif problem == "current":
            db.scalar(select(ScoreRunModel).where(ScoreRunModel.session_id == str(second.id), ScoreRunModel.is_current)).is_current = False
        elif problem == "protocol":
            row = db.scalar(select(ScoreResultModel).where(ScoreResultModel.session_id == str(second.id),
                                                          ScoreResultModel.scoring_protocol == "moves_v1"))
            row.scoring_protocol = "legacy"
        elif problem in {"stored_label", "stored_pins"}:
            row = db.scalar(select(ScoreResultModel).where(ScoreResultModel.session_id == str(second.id),
                                                          ScoreResultModel.scoring_protocol == "steps_v1"))
            if problem == "stored_label":
                row.session_record = {**row.session_record, "version_label": "recovery_day_v1"}
            else:
                row.session_record = {**row.session_record, "pins": {**row.session_record["pins"], "rubric_sha256": "0" * 64}}
    if problem == "family":
        chunk["family_ids"] = [str(uuid4())]
    elif problem == "unknown":
        chunk["version_label"] = "recovery_day_v2"
    elif problem == "v1":
        earlier = bundle(chunk["sessions"], chunk["family_ids"])
        assert post(client, operator_headers, earlier).status_code == 200
        chunk["version_label"] = "recovery_day_v1"
    elif problem == "duplicate":
        chunk["sessions"].append(chunk["sessions"][0])
    elif problem == "missing":
        chunk["sessions"][1]["session_id"] = str(uuid4())
    before = rows_bytes("score_runs", "score_results", "reports", "employer_session_views", "score_promotions")
    for dry_run in (True, False):
        response = switch(client, operator_headers, chunk, dry_run=dry_run)
        assert response.status_code in (409, 422), response.text
        assert response.json()["error_code"] == code
    assert rows_bytes(*before) == before


def test_switch_requires_a_delegated_principal():
    from app.services.score_version_audit import ScoreVersionAudit
    from app.core.principal_context import with_principal
    from app.schemas.score_switch import ScoreSwitchReverse
    from app.services.score_switch import switch_scores
    from fastapi import HTTPException

    with with_principal(None), pytest.raises(HTTPException) as raised:
        switch_scores(ScoreSwitchReverse(session_ids=[uuid4()]), dry_run=False, audit=ScoreVersionAudit())
    assert raised.value.status_code == 403
    assert raised.value.detail["error_code"] == "score_switch_principal_required"


def test_a_current_version_without_its_promotion_record_fails_closed(client, operator_headers, monkeypatch):
    from app.models.score_promotions import ScorePromotionModel
    from app.repositories.runtime import scoring_repository
    from app.repositories.sql_store import ScoreServingIntegrityError

    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    assert switch(client, operator_headers, chunk).status_code == 200
    with SessionLocal.begin() as db:
        db.delete(db.get(ScorePromotionModel, str(first.id)))
    with pytest.raises(ScoreServingIntegrityError, match="score_switch_promotion_missing"):
        scoring_repository.get_score(first.id)


def test_operator_route_returns_named_unavailable_and_unknown_organization_errors(client, operator_headers, monkeypatch):
    from app.db.router import TenantRoutingError
    from app.services import score_switch

    _, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    body = {"version_label": chunk["version_label"], "family_ids": chunk["family_ids"],
            "session_ids": [row["session_id"] for row in chunk["sessions"]]}
    response = client.post("/v1/operator/organizations/missing-switch-org/score-versions/promote",
                           params={"dry_run": False}, json=body, headers=operator_headers)
    assert response.status_code == 404 and response.json()["error_code"] == "score_switch_organization_not_found"
    def unavailable(tenant):
        raise TenantRoutingError("synthetic unavailable tenant")
    monkeypatch.setattr(score_switch, "get_session_for_tenant", unavailable)
    response = switch(client, operator_headers, chunk)
    assert response.status_code == 503 and response.json()["error_code"] == "score_switch_tenant_unavailable"


def test_reverse_refuses_if_current_run_changed(client, operator_headers, monkeypatch):
    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    assert switch(client, operator_headers, chunk).status_code == 200
    with SessionLocal.begin() as db:
        current = db.scalar(select(ScoreRunModel).where(ScoreRunModel.session_id == str(first.id), ScoreRunModel.is_current))
        current.is_current = False
        db.flush()
        old = db.scalar(select(ScoreRunModel).where(ScoreRunModel.session_id == str(first.id), ScoreRunModel.mode == "live"))
        old.is_current = True
    before = rows_bytes("score_runs", "reports", "score_promotions")
    response = switch(client, operator_headers, chunk, reverse=True)
    assert response.status_code == 409 and response.json()["error_code"] == "score_switch_current_run_changed"
    assert rows_bytes(*before) == before


@pytest.mark.parametrize(("bad", "code"), [
    ("prior_run", "score_switch_prior_result_missing"),
    ("prior_status", "score_switch_prior_result_missing"),
    ("prior_duplicate", "score_switch_prior_result_missing"),
    ("report_key", "score_switch_saved_rows_missing"),
    ("report_tenant", "score_switch_saved_rows_missing"),
    ("view_key", "score_switch_saved_rows_missing"),
    ("saved_result", "score_switch_report_mismatch"),
    ("saved_payload", "score_switch_report_mismatch"),
    ("current_result", "score_switch_report_mismatch"),
])
def test_reverse_checks_each_original_before_restoring_any_rows(client, operator_headers, monkeypatch, bad, code):
    from app.models.score_promotions import ScorePromotionModel

    first, second, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    assert switch(client, operator_headers, chunk).status_code == 200
    with SessionLocal.begin() as db:
        saved = db.get(ScorePromotionModel, str(first.id))
        other = db.get(ScorePromotionModel, str(second.id))
        if bad == "prior_run":
            saved.prior_run_id = other.prior_run_id
        elif bad == "prior_status":
            db.get(ScoreRunModel, saved.prior_run_id).status = "failed"
        elif bad == "prior_duplicate":
            prior = db.get(ScoreResultModel, saved.saved_report["score_result_id"])
            values = {column.key: getattr(prior, column.key) for column in inspect(ScoreResultModel).column_attrs}
            db.add(ScoreResultModel(**{**values, "id": str(uuid4())}))
        elif bad == "report_key":
            saved.saved_report = {**saved.saved_report, "session_id": other.session_id}
        elif bad == "report_tenant":
            saved.saved_report = {**saved.saved_report, "tenant_id": "tenant_b"}
        elif bad == "view_key":
            saved.saved_view = {"session_id": other.session_id, "tenant_id": other.tenant_id}
        elif bad == "saved_result":
            saved.saved_report = {**saved.saved_report, "score_result_id": other.saved_report["score_result_id"]}
        elif bad == "saved_payload":
            saved.saved_report = {**saved.saved_report, "payload": other.saved_report["payload"]}
        else:
            db.get(ReportModel, saved.session_id).payload = other.saved_report["payload"]
    before = rows_bytes("score_runs", "reports", "employer_session_views", "score_promotions")
    for dry_run in (True, False):
        response = switch(client, operator_headers, chunk, dry_run=dry_run, reverse=True)
        assert response.status_code == 409 and response.json()["error_code"] == code
        assert rows_bytes(*before) == before


def test_reverse_refuses_without_saved_rows_and_promote_refuses_twice(client, operator_headers, monkeypatch):
    _, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    response = switch(client, operator_headers, chunk, reverse=True)
    assert response.status_code == 409
    assert response.json()["error_code"] == "score_switch_saved_rows_missing"
    assert switch(client, operator_headers, chunk).status_code == 200
    before = rows_bytes("score_runs", "reports", "score_promotions")
    response = switch(client, operator_headers, chunk)
    assert response.status_code == 409
    assert response.json()["error_code"] == "score_switch_already_promoted"
    assert rows_bytes(*before) == before
