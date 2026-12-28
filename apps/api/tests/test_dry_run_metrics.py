"""Dry-run metrics service + CSV export endpoint.

The CSV is the runbook input to the dry-run evidence memo, so the tests
verify both the row shape (header order, datatype rendering, idempotent
empty values) and the integration: notice acknowledgement event, monitor
findings as evidence-gap events, and a downstream appeal all show up
correctly on the same row.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import event, update

from app.db.session import SessionLocal, engine
from app.models.entities import ScoreResultModel, ScoreRunModel
from app.repositories.score_run_results import ScoreServingIntegrityError
from helpers import FIXTURE_GENERATE, create_validated_case
from helpers import create_frozen_session, ensure_task_family, persist_scored_result, steps_score, valid_publish_payload

from app.services.dry_run_metrics import (
    _CSV_HEADER,
    compute_session_metrics,
    metrics_to_csv,
)
from app.services.jobs import process_jobs_until_empty
from app.repositories.runtime import session_repository
from app.repositories.store import store
from bound_family import publish_bound


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _bootstrap_session(client, admin_headers):
    case_res = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Dry-run Metrics Case",
            "scenario": "Investigate KPI change.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace"],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]

    generate = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "dry-run-metrics-gen-1"},
        json=FIXTURE_GENERATE,
    )
    assert generate.status_code == 202
    generated = _job_result(client, generate.json()["job_id"], admin_headers)
    task_family_id = generated["task_family"]["id"]

    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=admin_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review.status_code == 200
    publish = publish_bound(
        client, task_family_id,
        headers=admin_headers,
        json=valid_publish_payload(),
    )
    assert publish.status_code == 200

    session_res = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert session_res.status_code == 201
    return session_res.json()["id"]


def test_compute_session_metrics_handles_empty_tenant(client):
    # ``client`` fixture is required to ensure the in-memory schema is set up;
    # we don't make any HTTP calls in this test.
    del client
    rows = compute_session_metrics("tenant_a")
    assert rows == []


def test_compute_session_metrics_includes_audit_columns(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers)

    # Acknowledge the notice and emit one evidence-gap event so the row
    # exercises both the AEDT audit columns and the monitor counter.
    client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={"events": [{"event_type": "notice_acknowledged", "payload": {}}]},
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "score_evidence_gap",
                "payload": {"dimension_key": "primary_a"},
            }
        ], producer="scorer",
    )

    rows = compute_session_metrics("tenant_a")

    assert len(rows) == 1
    row = rows[0]
    assert str(row.session_id) == session_id
    assert row.candidate_id == "candidate_1"
    assert row.tool_version_at_decision is not None
    assert row.notice_delivered_at is not None
    assert row.notice_to_decision_minutes is not None
    assert row.score_evidence_gap_count == 1
    assert row.has_score is False
    assert row.overall_score is None
    assert row.has_human_review is False
    assert row.has_appeal is False


def test_compute_session_metrics_uses_frozen_template_identity(client):
    del client
    session = create_frozen_session(
        assessment_template_id="tpl_data_analyst",
        policy={"demo_template_id": "tpl_mutated_policy"},
    )
    family = store.task_families[session.task_family_id]
    family["generation_diagnostics"] = {
        **(family.get("generation_diagnostics") or {}),
        "template_id": "tpl_mutated_family",
    }
    store.task_families[session.task_family_id] = family

    rows = compute_session_metrics("tenant_a")

    assert len(rows) == 1
    assert rows[0].template_id == "tpl_data_analyst"


def test_compute_session_metrics_statement_count_ignores_session_count(client):
    del client
    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    def count(sessions: int) -> int:
        statements.clear()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            assert len(compute_session_metrics("tenant_a")) == sessions
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        return len(statements)

    create_frozen_session()
    compute_session_metrics("tenant_a")  # Warm the tenant routing cache.
    one = count(1)
    create_frozen_session()
    create_frozen_session()
    assert count(3) == one


@pytest.mark.parametrize("mutation,error", [
    ("not_current", "has score results but no completed current run"),
    ("record_mismatch", "steps_score_record_mismatch"),
    ("retired", None),
])
def test_compute_session_metrics_keeps_serving_score_rules(client, mutation, error):
    del client
    session = create_frozen_session(status="scored")
    persist_scored_result(session.id, steps_score(session.id))
    with SessionLocal() as db:
        if mutation == "not_current":
            db.execute(update(ScoreRunModel).values(is_current=False))
        elif mutation == "record_mismatch":
            db.execute(update(ScoreResultModel).values(overall_score=0.123))
        else:
            db.execute(update(ScoreResultModel).values(scoring_protocol="retired_v0"))
        db.commit()

    if error is not None:
        with pytest.raises((ScoreServingIntegrityError, ValidationError), match=error):
            compute_session_metrics("tenant_a")
        return
    row, = compute_session_metrics("tenant_a")
    assert (row.has_score, row.overall_score, row.score_status) == (True, None, "scoring_protocol_retired")


def test_compute_session_metrics_includes_a_score_that_commits_after_the_session_read(client, monkeypatch):
    del client
    session = create_frozen_session(status="scored")
    list_sessions = session_repository.list_session_rows

    def list_then_score(tenant_id):
        sessions = list_sessions(tenant_id)
        persist_scored_result(session.id, steps_score(session.id))
        return sessions

    monkeypatch.setattr(session_repository, "list_session_rows", list_then_score)
    row, = compute_session_metrics("tenant_a")
    assert (row.has_score, row.overall_score) == (True, 0.7)


def test_compute_session_metrics_excludes_void_sessions(client):
    del client
    create_frozen_session(status="void")

    assert compute_session_metrics("tenant_a") == []


def test_compute_session_metrics_marks_human_review_and_appeal(
    client, admin_headers, candidate_headers
):
    session_id = _bootstrap_session(client, admin_headers)

    client.put(
        f"/v1/reports/{session_id}/human-review",
        headers=admin_headers,
        json={"notes_markdown": "looks ok"},
    )
    client.post(
        "/v1/appeals",
        headers=candidate_headers,
        json={"session_id": session_id, "reason": "please re-review"},
    )

    rows = compute_session_metrics("tenant_a")
    assert len(rows) == 1
    assert rows[0].has_human_review is True
    assert rows[0].has_appeal is True


def test_metrics_csv_has_stable_header_and_renders_none_as_blank():
    from app.services.dry_run_metrics import DryRunSessionMetrics

    row = DryRunSessionMetrics(
        session_id=uuid4(),
        candidate_id="candidate_1",
        task_family_id=uuid4(),
        template_id=None,
        status="active",
        created_at=datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc),
        tool_version_at_decision="0.6.0",
        notice_delivered_at=None,
        notice_to_decision_minutes=None,
        score_evidence_gap_count=0,
        has_score=False,
        overall_score=None,
        has_human_review=False,
        has_appeal=False,
    )
    csv_text = metrics_to_csv([row])
    lines = csv_text.strip().split("\n")
    assert lines[0] == ",".join(_CSV_HEADER)
    body_cells = lines[1].split(",")
    # template_id, notice_delivered_at, notice_to_decision_minutes and overall_score
    # are all None → empty cells (no literal "None" written).
    assert "" in body_cells
    assert "None" not in csv_text
    # Bools render as lowercase strings for spreadsheet compatibility.
    assert "false" in body_cells


def test_csv_endpoint_returns_text_csv_with_attachment(client, admin_headers):
    _bootstrap_session(client, admin_headers)

    response = client.get("/v1/dry-run-metrics/sessions.csv", headers=admin_headers)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "dry-run-sessions.csv" in response.headers.get("content-disposition", "")
    body = response.text
    header_line = body.splitlines()[0]
    assert header_line == ",".join(_CSV_HEADER)
    # A single bootstrapped session yields header + 1 data line.
    assert len(body.splitlines()) == 2


def test_csv_endpoint_serves_no_model_confidence_to_an_employer_role(client, hiring_specialist_headers):
    # Employer roles download this CSV; no surface shows them model confidence (DESIGN.md §7).
    session = create_frozen_session(status="scored")
    persist_scored_result(session.id, steps_score(session.id))

    response = client.get("/v1/dry-run-metrics/sessions.csv", headers=hiring_specialist_headers)

    assert response.status_code == 200, response.text
    header, row = response.text.splitlines()[:2]
    assert "confidence" not in header.split(",")
    assert row.split(",")[header.split(",").index("has_score")] == "true"


def test_csv_endpoint_requires_reviewer_role(client, candidate_headers):
    response = client.get("/v1/dry-run-metrics/sessions.csv", headers=candidate_headers)
    assert response.status_code == 403


def test_csv_endpoint_isolates_by_tenant(client, admin_headers):
    """A second tenant's sessions must not appear in tenant_a's CSV."""
    from session_instrument_fixtures import session_instrument_columns

    _bootstrap_session(client, admin_headers)
    # Spoof a row directly into the store under a different tenant — exercises
    # the tenant filter without standing up a second tenant's fixtures.
    other_session_id = uuid4()
    other_task_family_id = str(uuid4())
    ensure_task_family(other_task_family_id, tenant_id="tenant_other")
    store.sessions[other_session_id] = {
        "id": str(other_session_id),
        "tenant_id": "tenant_other",
        **session_instrument_columns('tenant_other'),
        "task_family_id": other_task_family_id,
        "candidate_id": "candidate_other",
        "status": "active",
        "policy": {},
        "config_snapshot": {},
        "final_response": None,
        "tool_version_at_decision": "0.6.0",
        "notice_delivered_at": None,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    response = client.get("/v1/dry-run-metrics/sessions.csv", headers=admin_headers)
    assert response.status_code == 200
    assert "candidate_other" not in response.text


def test_metrics_release_validated_scores_while_streaming(monkeypatch):
    import weakref
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from app.services import dry_run_metrics

    validate = dry_run_metrics.ScoreResult.model_validate
    refs = []

    def track(payload):
        result = validate(payload)
        refs.append(weakref.ref(result))
        return result

    now = datetime.now(timezone.utc)
    sessions = [SimpleNamespace(
        id=uuid4(), candidate_id="fixture", task_family_id=uuid4(), status="scored", is_preview=False,
        created_at=now, updated_at=now, tool_version_at_decision=None, notice_delivered_at=None,
    ) for _ in range(3)]

    def scores(keys, **kwargs):
        for key in keys:
            yield key, steps_score(UUID(key)).model_dump(mode="json")
            assert refs[-1]() is None

    monkeypatch.setattr(session_repository, "list_session_rows", lambda _: sessions)
    monkeypatch.setattr(store, "current_score_results", scores)
    monkeypatch.setattr(dry_run_metrics.ScoreResult, "model_validate", track)
    monkeypatch.setattr(dry_run_metrics, "get_session_for_tenant", lambda _: nullcontext(MagicMock()))
    assert [row.overall_score for row in compute_session_metrics("tenant_a")] == [0.7] * len(sessions)
