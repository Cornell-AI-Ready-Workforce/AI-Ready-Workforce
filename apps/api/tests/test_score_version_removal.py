"""Only unserved lab history leaves a promoted session, after an exact payload proof."""

import hashlib
import json
from uuid import uuid4

from sqlalchemy import null, select, text

from app.db.session import SessionLocal
from app.models.entities import EmployerSessionViewModel, ScoreResultModel, ScoreRunModel
from app.models.events import PlatformOperatorAuditLogModel
from test_retired_copies_reads import _digest
from test_score_switch import ORIGINAL, imported_pair, rows_bytes, switch
from test_score_version_import import TENANT, bundle, entry, post, registered_tenant  # noqa: F401


def removal_request(client, headers, session_ids, *, dry_run=True, payload_sha256=None, tenant=TENANT):
    body = {"session_ids": [str(value) for value in session_ids]}
    if payload_sha256 is not None:
        body["payload_sha256"] = payload_sha256
    return client.post(f"/v1/operator/organizations/{tenant}/score-versions/remove",
                       params={"dry_run": dry_run}, json=body, headers=headers)


def prepared_versions(client, operator_headers, monkeypatch, *, promote=True):
    first, second, run_id, chunk = imported_pair(client, operator_headers, monkeypatch)
    earlier = bundle([entry(first.id), entry(second.id, task=2)], chunk["family_ids"])
    response = post(client, operator_headers, earlier)
    assert response.status_code == 200, response.text
    if promote:
        response = switch(client, operator_headers, chunk)
        assert response.status_code == 200, response.text
    return first, second, run_id, chunk


def test_removal_dry_run_is_canonical_and_writes_nothing_then_removes_exact_rows(client, operator_headers, monkeypatch):
    first, second, _, _ = prepared_versions(client, operator_headers, monkeypatch)
    retained = {str(uuid4()): "live", str(uuid4()): None}
    with SessionLocal.begin() as db:
        for run_id, mode in retained.items():
            db.add(ScoreRunModel(id=run_id, tenant_id=TENANT, session_id=str(first.id),
                scorer_version="synthetic-test", rubric_record_id="synthetic", rubric_version="moves",
                status="failed", is_current=False, mode=mode if mode is not None else null()))
    with SessionLocal() as db:
        assert dict(db.execute(select(ScoreRunModel.id, ScoreRunModel.mode).where(
            ScoreRunModel.id.in_(retained))).all()) == retained
    before = rows_bytes("sessions", "assessment_participants", "reports", "employer_session_views", "score_promotions",
                        "score_runs", "score_results", "event_logs", "job_runs", "platform_operator_audit_logs")
    response = removal_request(client, operator_headers, [second.id, first.id])
    assert response.status_code == 200, response.text
    body = response.json()
    payload = json.loads(body["payload"])
    assert {row["id"] for row in payload["score_runs"]}.isdisjoint(retained)
    assert body["count"] == 4
    assert len(payload["score_runs"]) == len(payload["score_results"]) == 2
    assert all(row["rubric_version"] == "recovery_day_v1" and not row["is_current"] for row in payload["score_runs"])
    assert json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) == body["payload"]
    assert hashlib.sha256(body["payload"].encode("utf-8")).hexdigest() == body["payload_sha256"]
    assert rows_bytes(*before) == before
    with SessionLocal() as db:
        runs = db.scalars(select(ScoreRunModel)).all()
        results = db.scalars(select(ScoreResultModel)).all()
    run_ids = {row["id"] for row in payload["score_runs"]}
    result_ids = {row["id"] for row in payload["score_results"]}
    response = removal_request(client, operator_headers, [first.id, second.id], dry_run=False,
                               payload_sha256=body["payload_sha256"])
    assert response.status_code == 200 and response.json()["count"] == 4, response.text
    with SessionLocal() as db:
        assert dict(db.execute(select(ScoreRunModel.id, ScoreRunModel.mode).where(
            ScoreRunModel.id.in_(retained))).all()) == retained
        assert set(db.scalars(select(ScoreRunModel.id))) == {row.id for row in runs} - run_ids
        assert set(db.scalars(select(ScoreResultModel.id))) == {row.id for row in results} - result_ids
        ledger = db.scalars(select(PlatformOperatorAuditLogModel).where(
            PlatformOperatorAuditLogModel.action.like("operator_score_version_remove%"))).all()
        assert len(ledger) == 1
        assert ledger[0].action == "operator_score_version_remove:runs:2:results:2"
    kept = {key: value for key, value in before.items() if key not in ("score_runs", "score_results", "platform_operator_audit_logs")}
    assert rows_bytes(*kept) == kept


def test_promote_remove_reverse_restores_original_reports_and_views_byte_for_byte(client, operator_headers, monkeypatch):
    first, second, _, chunk = prepared_versions(client, operator_headers, monkeypatch, promote=False)
    with SessionLocal.begin() as db:
        db.add(EmployerSessionViewModel(session_id=str(first.id), tenant_id=TENANT, payload={"score": 60},
            projection_version="1.0.0", created_at=ORIGINAL, updated_at=ORIGINAL))
    _digest(first.id)
    original = rows_bytes("reports", "employer_session_views", "interpretation_views", "session_memory_digests", "memory_entries", "memory_chunks")
    with SessionLocal() as db:
        old_runs = db.scalars(text("SELECT row_to_json(r)::text FROM score_runs r WHERE mode = 'live' ORDER BY id")).all()
    assert switch(client, operator_headers, chunk).status_code == 200
    response = removal_request(client, operator_headers, [first.id, second.id])
    assert response.status_code == 200, response.text
    response = removal_request(client, operator_headers, [first.id, second.id], dry_run=False,
                               payload_sha256=response.json()["payload_sha256"])
    assert response.status_code == 200, response.text
    assert switch(client, operator_headers, chunk, reverse=True).status_code == 200
    assert rows_bytes(*original) == original
    with SessionLocal() as db:
        assert db.scalars(text("SELECT row_to_json(r)::text FROM score_runs r WHERE mode = 'live' ORDER BY id")).all() == old_runs


def test_empty_removal_is_not_an_error_and_real_call_writes_no_ledger(client, operator_headers, monkeypatch):
    first, second, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    assert switch(client, operator_headers, chunk).status_code == 200
    before = rows_bytes("score_runs", "score_results", "score_promotions", "platform_operator_audit_logs")
    dry = removal_request(client, operator_headers, [first.id, second.id])
    assert dry.status_code == 200 and dry.json()["count"] == 0
    assert json.loads(dry.json()["payload"]) == {"score_runs": [], "score_results": []}
    result = removal_request(client, operator_headers, [first.id, second.id], dry_run=False,
                             payload_sha256=dry.json()["payload_sha256"])
    assert result.status_code == 200 and result.json()["count"] == 0
    assert rows_bytes(*before) == before
