"""Phase 1.2 expand — session-derived stores auto-resolve tenant_id on insert.

These tests prove that writes through the existing store APIs end up with
``tenant_id`` populated on the row, even though current callers do not pass
``tenant_id`` in the payload. The persistence layer auto-resolves from
``sessions.tenant_id`` for the surviving session-derived tables.

The Phase 1.4 contract migration will set these columns to NOT NULL, so any
write path that bypasses the persistence layer (or hits a missing parent)
will fail loudly there.
"""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.sessions import (
    DeliverableModel,
    OralResponseModel,
)
from app.models.events import (
    EventLogModel,
)
from app.models.retention import (
    ExportRunModel,
)
from app.models.entities import (
    ReportModel,
    ScoreResultModel,
    ScoreRunModel,
)
from app.events import build_stream_events
from app.repositories.store import store


def _seed_session(client, admin_headers, reviewer_headers) -> str:
    """Use the existing bootstrap helper to create a session in tenant_a."""
    from tests.resource_bootstrap import bootstrap_resources

    ids = bootstrap_resources(client, admin_headers, reviewer_headers)
    return ids["session_id"]


def _all_rows(model, session_id):
    with SessionLocal() as db:
        return list(
            db.execute(select(model).where(model.session_id == session_id)).scalars().all()
        )


def _all_rows_by_run(model, run_id):
    with SessionLocal() as db:
        return list(
            db.execute(select(model).where(model.run_id == run_id)).scalars().all()
        )


def test_event_log_append_resolves_tenant_id(client, admin_headers, reviewer_headers):
    session_id = _seed_session(client, admin_headers, reviewer_headers)
    store.session_events.append_batch(
        session_id,
        build_stream_events(
            [{"event_type": "notice_acknowledged", "payload": {"source": "tenant_smoke"}}],
            producer="session_ingest",
        ),
    )
    rows = _all_rows(EventLogModel, session_id)
    smoke_rows = [r for r in rows if r.event_type == "notice_acknowledged"]
    assert smoke_rows, "expected the appended event_log row to land"
    for row in smoke_rows:
        assert row.tenant_id == "tenant_a"


def test_score_setitem_resolves_tenant_id(client, admin_headers, reviewer_headers):
    session_id = _seed_session(client, admin_headers, reviewer_headers)
    # score_results carries a composite FK to score_runs (SQLite now enforces
    # it); seed the run the score points at before inserting the score.
    with SessionLocal() as db:
        db.add(
            ScoreRunModel(
                id="00000000-0000-0000-0000-0000000abcdf",
                tenant_id="tenant_a",
                session_id=session_id,
                scorer_version="test",
                rubric_record_id="test",
                rubric_version="test",
                status="completed",
            )
        )
        db.commit()
    store.scores["00000000-0000-0000-0000-0000000abcde"] = {
        "id": "00000000-0000-0000-0000-0000000abcde",
        "session_id": session_id,
        "score_run_id": "00000000-0000-0000-0000-0000000abcdf",
        "objective_metrics": {},
        "overall_score": 0.5,
        "dimension_scores": {},
        "confidence": 0.5,
        "needs_human_review": False,
        "scorer_version": "test",
        "rubric_version": "test",
        "task_family_version": "test",
        "model_id": "test",
        "llm_traces": [],
        "dimension_evidence": {},
        "trigger_codes": [],
        "trigger_impacts": [],
    }
    with SessionLocal() as db:
        row = db.execute(
            select(ScoreResultModel).where(ScoreResultModel.session_id == session_id)
        ).scalar_one()
    assert row.tenant_id == "tenant_a"


def test_report_setitem_resolves_tenant_id(client, admin_headers, reviewer_headers):
    session_id = _seed_session(client, admin_headers, reviewer_headers)
    store.reports[session_id] = {"score_result": {"id": str(uuid4())}}
    with SessionLocal() as db:
        row = db.execute(
            select(ReportModel).where(ReportModel.session_id == session_id)
        ).scalar_one()
    assert row.tenant_id == "tenant_a"


def test_export_setitem_resolves_tenant_id(client, admin_headers, reviewer_headers):
    session_id = _seed_session(client, admin_headers, reviewer_headers)
    run_id = "00000000-0000-0000-0000-0000000ee123"
    store.exports[run_id] = {"run_id": run_id, "session_id": session_id}
    rows = _all_rows_by_run(ExportRunModel, run_id)
    assert rows
    assert rows[0].tenant_id == "tenant_a"


def test_deliverable_setitem_resolves_tenant_id(client, admin_headers, reviewer_headers):
    session_id = _seed_session(client, admin_headers, reviewer_headers)
    deliverable_id = "00000000-0000-0000-0000-0000000d1234"
    store.session_deliverables[deliverable_id] = {
        "id": deliverable_id,
        "session_id": session_id,
        "deliverable_type": "report",
        "content_markdown": "hello",
        "embedded_artifacts": [],
        "status": "draft",
    }
    with SessionLocal() as db:
        row = db.get(DeliverableModel, deliverable_id)
    assert row is not None
    assert row.tenant_id == "tenant_a"


def test_oral_response_setitem_resolves_tenant_id(client, admin_headers, reviewer_headers):
    session_id = _seed_session(client, admin_headers, reviewer_headers)
    response_id = "00000000-0000-0000-0000-0000000a4321"
    store.session_oral_responses[response_id] = {
        "id": response_id,
        "session_id": session_id,
        "clip_type": "answer",
        "duration_ms": 1000,
        "mime_type": "audio/wav",
        "status": "complete",
        "transcript_text": "hi",
        "transcription_model": "test",
    }
    with SessionLocal() as db:
        row = db.get(OralResponseModel, response_id)
    assert row is not None
    assert row.tenant_id == "tenant_a"
