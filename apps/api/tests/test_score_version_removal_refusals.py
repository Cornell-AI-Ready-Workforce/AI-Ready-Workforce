"""A refused removal leaves every selected session untouched."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.principal_context import with_principal
from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
from app.models.jobs import JobRunModel
from app.models.judge_checkpoints import StepsJudgeCheckpointModel
from app.models.model_calls import LLMCallRecordModel
from app.models.score_promotions import ScorePromotionModel
from app.models.sessions import SessionModel
from app.schemas.score_version_removal import ScoreVersionRemovalRequest
from app.services.score_version_removal import remove_score_versions
from test_score_switch import rows_bytes
from test_score_version_import import TENANT, registered_tenant  # noqa: F401
from test_score_version_removal import prepared_versions, removal_request

TABLES = ("score_runs", "score_results", "score_promotions", "reports", "employer_session_views",
          "sessions", "job_runs", "llm_call_records", "steps_judge_checkpoints")


@pytest.mark.parametrize("problem,code", [
    ("preview", "score_switch_session_preview"),
    ("participant_preview", "score_switch_session_preview"),
    ("pending", "score_switch_score_job_active"),
    ("running", "score_switch_score_job_active"),
    ("retrying", "score_switch_score_job_active"),
    ("missing", "score_switch_session_not_found"),
    ("duplicate", "score_switch_session_duplicate"),
    ("promotion", "score_switch_saved_rows_missing"),
    ("current", "score_switch_current_run_invalid"),
    ("status", "score_switch_current_run_invalid"),
    ("result", "score_switch_current_run_invalid"),
    ("changed", "score_switch_current_run_changed"),
    ("nonfinite", "score_switch_removal_payload_invalid"),
])
def test_refusal_is_atomic_for_the_chunk(client, operator_headers, monkeypatch, problem, code):
    first, second, _, _ = prepared_versions(client, operator_headers, monkeypatch)
    ids = [first.id, second.id]
    with SessionLocal.begin() as db:
        current = db.scalar(select(ScoreRunModel).where(ScoreRunModel.session_id == str(second.id), ScoreRunModel.is_current))
        if problem == "preview":
            db.get(SessionModel, str(second.id)).is_preview = True
        elif problem == "participant_preview":
            db.scalar(select(AssessmentParticipantModel).where(AssessmentParticipantModel.session_id == str(second.id))).is_preview = True
        elif problem in {"pending", "running", "retrying"}:
            db.add(JobRunModel(id=str(uuid4()), tenant_id=TENANT, created_by="test", job_type="score", target_type="session",
                               target_id=str(second.id), status=problem, request_payload={}))
        elif problem == "promotion":
            db.delete(db.get(ScorePromotionModel, str(second.id)))
        elif problem == "current":
            current.is_current = False
        elif problem == "status":
            current.status = "failed"
        elif problem == "result":
            db.delete(db.scalar(select(ScoreResultModel).where(ScoreResultModel.score_run_id == current.id)))
        elif problem == "changed":
            current.is_current = False
            db.flush()
            db.scalar(select(ScoreRunModel).where(ScoreRunModel.session_id == str(second.id), ScoreRunModel.mode == "live")).is_current = True
        elif problem == "nonfinite":
            db.scalar(select(ScoreResultModel).where(ScoreResultModel.session_id == str(second.id),
                ScoreResultModel.rubric_version == "recovery_day_v1")).overall_score = float("nan")
    if problem == "missing":
        ids[1] = uuid4()
    elif problem == "duplicate":
        ids.append(first.id)
    before = rows_bytes(*TABLES)
    for dry_run in (True, False):
        response = removal_request(client, operator_headers, ids, dry_run=dry_run,
                                   payload_sha256=None if dry_run else "0" * 64)
        assert response.status_code in (409, 422), response.text
        assert response.json()["error_code"] == code
    assert rows_bytes(*TABLES) == before


@pytest.mark.parametrize("dependency", ["call", "checkpoint", "report"])
def test_any_other_table_dependency_refuses_without_cascade(client, operator_headers, monkeypatch, dependency):
    first, second, _, _ = prepared_versions(client, operator_headers, monkeypatch)
    dry = removal_request(client, operator_headers, [first.id, second.id])
    assert dry.status_code == 200, dry.text
    with SessionLocal.begin() as db:
        run = db.scalar(select(ScoreRunModel).where(ScoreRunModel.session_id == str(second.id),
                                                  ScoreRunModel.rubric_version == "recovery_day_v1"))
        if dependency == "call":
            db.add(LLMCallRecordModel(id=str(uuid4()), tenant_id=TENANT, agent_type="score", model_id_called="test",
                model_id_served="test", purpose="score", request_fingerprint="0" * 64, score_run_id=run.id,
                raw_response_body="", latency_ms=0))
        elif dependency == "checkpoint":
            job_id = str(uuid4())
            db.add(JobRunModel(id=job_id, tenant_id=TENANT, created_by="test", job_type="score", target_type="session",
                               target_id=str(second.id), status="completed", request_payload={}))
            db.flush()
            db.add(StepsJudgeCheckpointModel(tenant_id=TENANT, job_id=job_id, dimension="description", session_id=str(second.id),
                source_score_run_id=run.id, source_job_attempt=1, payload_version=1, binding_sha256="0" * 64,
                binding_manifest={}, payload_sha256="0" * 64, payload={}))
        else:
            result = db.scalar(select(ScoreResultModel).where(ScoreResultModel.score_run_id == run.id))
            db.get(ReportModel, str(second.id)).payload = {"score_result": {"id": result.id}}
    before = rows_bytes(*TABLES)
    for dry_run in (True, False):
        response = removal_request(client, operator_headers, [first.id, second.id], dry_run=dry_run,
                                   payload_sha256=None if dry_run else dry.json()["payload_sha256"])
        assert response.status_code == 409, response.text
        assert response.json()["error_code"] == "score_switch_removal_dependent_row"
    assert rows_bytes(*TABLES) == before


def test_payload_mismatch_refuses_and_a_changed_stored_row_invalidates_the_proof(client, operator_headers, monkeypatch):
    first, second, _, _ = prepared_versions(client, operator_headers, monkeypatch)
    dry = removal_request(client, operator_headers, [first.id, second.id])
    assert dry.status_code == 200, dry.text
    for digest in ("0" * 64, dry.json()["payload_sha256"]):
        if digest != "0" * 64:
            with SessionLocal.begin() as db:
                row = db.scalar(select(ScoreResultModel).where(ScoreResultModel.session_id == str(second.id),
                                                               ScoreResultModel.rubric_version == "recovery_day_v1"))
                row.objective_metrics = {"synthetic": "é"}
        before = rows_bytes(*TABLES)
        response = removal_request(client, operator_headers, [first.id, second.id], dry_run=False, payload_sha256=digest)
        assert response.status_code == 409, response.text
        assert response.json()["error_code"] == "score_switch_removal_payload_mismatch"
        assert rows_bytes(*TABLES) == before


@pytest.mark.parametrize("dry_run,proof,code", [
    (True, "0" * 64, "score_switch_removal_payload_forbidden"),
    (True, None, "score_switch_removal_payload_forbidden"),
    (False, None, "score_switch_removal_payload_required"),
    (False, "bad", "validation_error"),
])
def test_request_proof_rules(client, operator_headers, dry_run, proof, code):
    response = client.post(f"/v1/operator/organizations/{TENANT}/score-versions/remove", params={"dry_run": dry_run},
        json={"session_ids": [str(uuid4())], "payload_sha256": proof}, headers=operator_headers)
    assert response.status_code == 422 and response.json()["error_code"] == code, response.text


def test_real_call_requires_a_proof_when_field_is_absent(client, operator_headers):
    response = removal_request(client, operator_headers, [uuid4()], dry_run=False)
    assert response.status_code == 422 and response.json()["error_code"] == "score_switch_removal_payload_required"


def test_removal_requires_a_delegated_principal():
    from app.services.score_version_audit import ScoreVersionAudit

    with with_principal(None), pytest.raises(HTTPException) as raised:
        remove_score_versions(ScoreVersionRemovalRequest(session_ids=[uuid4()]), dry_run=True, audit=ScoreVersionAudit())
    assert raised.value.status_code == 403 and raised.value.detail["error_code"] == "score_switch_principal_required"


def test_removal_operator_route_named_errors_and_auth(client, operator_headers, monkeypatch):
    from app.db.router import TenantRoutingError
    from app.services import score_version_removal

    body = {"session_ids": [str(uuid4())]}
    route = f"/v1/operator/organizations/{TENANT}/score-versions/remove"
    assert client.post(route, params={"dry_run": True}, json=body).status_code == 401
    response = client.post("/v1/operator/organizations/missing-org/score-versions/remove", params={"dry_run": True},
                           json=body, headers=operator_headers)
    assert response.status_code == 404 and response.json()["error_code"] == "score_switch_organization_not_found"

    def unavailable(tenant):
        raise TenantRoutingError("synthetic unavailable tenant")

    monkeypatch.setattr(score_version_removal, "get_session_for_tenant", unavailable)
    response = client.post(route, params={"dry_run": True}, json=body, headers=operator_headers)
    assert response.status_code == 503 and response.json()["error_code"] == "score_switch_tenant_unavailable"
