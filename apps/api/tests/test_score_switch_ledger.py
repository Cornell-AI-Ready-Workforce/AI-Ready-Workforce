"""Real score-version operations audit success and failure through the shared ledger."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import platform_operator_audit
from app.db.session import SessionLocal
from app.models.events import PlatformOperatorAuditLogModel
from app.models.sessions import SessionModel
from app.models.entities import ScoreRunModel
from app.models.score_promotions import ScorePromotionModel
from app.services import score_switch, score_version_removal
from app.api.v1.endpoints import score_switch as switch_endpoint
from test_score_switch import rows_bytes, switch
from test_score_version_import import TENANT, bundle, entry, post, registered_tenant, served_session  # noqa: F401
from test_score_version_removal import prepared_versions, removal_request


def _prepare(client, headers, monkeypatch, operation):
    first, second, _, chunk = prepared_versions(client, headers, monkeypatch, promote=operation != "promote")
    return first, second, chunk


def _call(client, headers, operation, first, second, chunk, *, dry_run=False):
    if operation == "remove":
        proof = None
        if not dry_run:
            dry = removal_request(client, headers, [first.id, second.id])
            # A real refusal still needs a syntactically valid proof.
            proof = dry.json().get("payload_sha256", "0" * 64)
        return removal_request(client, headers, [first.id, second.id], dry_run=dry_run, payload_sha256=proof)
    return switch(client, headers, chunk, dry_run=dry_run, reverse=operation == "reverse")


def _ledger(operation):
    with SessionLocal() as db:
        return db.scalars(select(PlatformOperatorAuditLogModel).where(
            PlatformOperatorAuditLogModel.action.like(f"operator_score_version_{operation}%"))).all()


def _shared_spy(monkeypatch):
    calls = []

    def append(**values):
        calls.append(values)
        platform_operator_audit.append_platform_operator_audit(**values)

    # This contract requires the shared-ledger function, not a tenant transaction.
    monkeypatch.setattr(switch_endpoint, "append_platform_operator_audit", append)
    return calls


@pytest.mark.parametrize("operation", ["promote", "reverse", "remove"])
@pytest.mark.parametrize("outcome", ["success", "error"])
def test_real_call_writes_one_shared_ledger_row(client, operator_headers, monkeypatch, operation, outcome):
    first, second, chunk = _prepare(client, operator_headers, monkeypatch, operation)
    if outcome == "error":
        with SessionLocal.begin() as db:
            if operation == "reverse":
                from app.models.entities import ReportModel

                db.delete(db.get(ReportModel, str(second.id)))
            else:
                db.get(SessionModel, str(second.id)).is_preview = True
    before = {row.id for row in _ledger(operation)}
    calls = _shared_spy(monkeypatch)
    response = _call(client, operator_headers, operation, first, second, chunk)
    assert response.status_code == (200 if outcome == "success" else 409), response.text
    added = [row for row in _ledger(operation) if row.id not in before]
    assert len(added) == len(calls) == 1
    assert added[0].outcome == calls[0]["outcome"] == outcome
    assert added[0].target_tenant_id == calls[0]["target_tenant_id"] == TENANT
    assert calls[0]["actor_subject"] == added[0].actor_subject
    assert calls[0]["action"] == added[0].action


@pytest.mark.parametrize("operation", ["promote", "reverse", "remove"])
def test_failed_commit_rolls_back_serving_rows_and_writes_one_shared_error(client, operator_headers, monkeypatch, operation):
    first, second, chunk = _prepare(client, operator_headers, monkeypatch, operation)
    before = rows_bytes("reports", "employer_session_views", "score_runs", "score_results", "score_promotions")
    ledger_ids = {row.id for row in _ledger(operation)}
    module = score_version_removal if operation == "remove" else score_switch
    original = module.get_session_for_tenant

    def failing_session(tenant):
        db = original(tenant)

        def fail_commit():
            raise RuntimeError("synthetic_commit_failure")

        monkeypatch.setattr(db, "commit", fail_commit)
        return db

    monkeypatch.setattr(module, "get_session_for_tenant", failing_session)
    calls = _shared_spy(monkeypatch)
    with pytest.raises(RuntimeError, match="synthetic_commit_failure"):
        _call(client, operator_headers, operation, first, second, chunk)
    added = [row for row in _ledger(operation) if row.id not in ledger_ids]
    assert len(added) == len(calls) == 1
    assert added[0].outcome == calls[0]["outcome"] == "error"
    assert rows_bytes(*before) == before


@pytest.mark.parametrize("operation", ["promote", "reverse", "remove"])
@pytest.mark.parametrize("refused", [False, True])
def test_dry_run_writes_no_operator_ledger_row(client, operator_headers, monkeypatch, operation, refused):
    first, second, chunk = _prepare(client, operator_headers, monkeypatch, operation)
    if refused:
        with SessionLocal.begin() as db:
            db.get(SessionModel, str(second.id)).is_preview = True
        # Reverse does not have a preview guard, so its refused case uses an absent report.
        if operation == "reverse":
            from app.models.entities import ReportModel

            with SessionLocal.begin() as db:
                db.delete(db.get(ReportModel, str(second.id)))
    before = rows_bytes("platform_operator_audit_logs")
    calls = _shared_spy(monkeypatch)
    response = _call(client, operator_headers, operation, first, second, chunk, dry_run=True)
    assert response.status_code == (409 if refused else 200), response.text
    assert calls == []
    assert rows_bytes(*before) == before


def _failing_success_audit(monkeypatch):
    original = platform_operator_audit.append_operator_audit_in_session
    outcomes = []

    def fail_success(db, **values):
        outcomes.append(values["outcome"])
        if values["outcome"] == "success":
            raise RuntimeError("synthetic_shared_ledger_failure")
        return original(db, **values)

    monkeypatch.setattr(platform_operator_audit, "append_operator_audit_in_session", fail_success)
    return outcomes


@pytest.mark.parametrize("operation", ["promote", "reverse", "remove"])
def test_success_audit_failure_does_not_record_a_committed_call_as_error(client, operator_headers, monkeypatch, operation):
    first, second, chunk = _prepare(client, operator_headers, monkeypatch, operation)
    ledger_ids = {row.id for row in _ledger(operation)}
    outcomes = _failing_success_audit(monkeypatch)
    with TestClient(client.app, raise_server_exceptions=False) as opaque_client:
        response = _call(opaque_client, operator_headers, operation, first, second, chunk)
    assert response.status_code == 500
    assert outcomes == ["success"]
    assert [row for row in _ledger(operation) if row.id not in ledger_ids] == []
    with SessionLocal() as db:
        for session in (first, second):
            promotion = db.get(ScorePromotionModel, str(session.id))
            current = db.scalar(select(ScoreRunModel).where(ScoreRunModel.session_id == str(session.id),
                                                            ScoreRunModel.is_current))
            if operation == "reverse":
                assert promotion is None and current.mode == "live"
            else:
                assert promotion is not None and current.id == promotion.promoted_run_id
            if operation == "remove":
                assert db.scalar(select(ScoreRunModel.id).where(ScoreRunModel.session_id == str(session.id),
                    ScoreRunModel.rubric_version == "recovery_day_v1")) is None


def test_import_success_audit_failure_also_returns_500_without_an_error_row(client, operator_headers, monkeypatch):
    session_id, family_id = served_session()
    ledger_ids = {row.id for row in _ledger("import")}
    outcomes = _failing_success_audit(monkeypatch)
    with TestClient(client.app, raise_server_exceptions=False) as opaque_client:
        response = post(opaque_client, operator_headers, bundle([entry(session_id)], [family_id]))
    assert response.status_code == 500
    assert outcomes == ["success"]
    assert [row for row in _ledger("import") if row.id not in ledger_ids] == []
    with SessionLocal() as db:
        assert db.scalar(select(ScoreRunModel.id).where(ScoreRunModel.session_id == str(session_id),
                                                       ScoreRunModel.mode == "lab_import")) is not None
