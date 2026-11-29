"""Phase 2B.4 — analytics outbox emits pseudonymous aggregates only.

Every analytics column is either a pseudonymous ``cohort_id``, a metric, or a
coarse identifier/type. Fixed emitter signatures keep candidate content and direct
identity fields out of the rows and delivery payloads.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import subprocess
import sys
from urllib.error import HTTPError
from error_log_helpers import SENTINEL, error_logs as error_logs
import pytest
from sqlalchemy import select

from helpers import create_frozen_session, persist_scored_result, steps_score
from app.db.session import SessionLocal
from app.models.entities import (
    AnalyticsAICallSummaryModel,
    AnalyticsDeliveryEventModel,
    AnalyticsReviewOverrideModel,
    AnalyticsScoreCompletionModel,
    AnalyticsSessionSubmissionModel,
)
from app.models.instruments import (
    CaseSpecModel,
    TaskFamilyModel,
)
from app.models.sessions import (
    SessionModel,
)
from app.providers.litellm_provider import LiteLLMProvider
from app.providers.llm_call_context import LLMCallContext
from app.schemas.cases import CaseSpec
from app.schemas.contracts import Interpretation, Report
from app.services import analytics_delivery
from app.core import analytics_events
from app.db import analytics_outbox as outbox
from app.services.assistant import assistant_reply
from app.services.generation import generate_from_case
from app.core.analytics_delivery_config import AnalyticsDeliveryConfig, AnalyticsDeliveryConfigError


# ---------------------------------------------------------------------------
# Cohort-id hashing
# ---------------------------------------------------------------------------


def test_best_effort_emit_logs_sanitized_correlated_failure(monkeypatch, caplog):
    private_marker = "alice@example.com SSN 123-45-6789"

    def failed_emit():
        raise RuntimeError(f"database rejected payload containing {private_marker}")

    monkeypatch.setattr(
        "app.core.analytics_events.get_request_id",
        lambda: "analytics-correlation-1",
    )
    with caplog.at_level(logging.ERROR, logger="aiw.analytics"):
        result = analytics_events._safe_emit("session_submitted", failed_emit)

    assert result is None
    record = next(
        record
        for record in caplog.records
        if record.getMessage() == "analytics_outbox_emit_failed"
    )
    assert record.analytics_event == "session_submitted"
    assert record.request_id == "analytics-correlation-1"
    assert record.error_type == "RuntimeError"
    assert private_marker not in caplog.text


def test_cohort_id_is_stable_for_same_inputs(client) -> None:
    a = outbox.cohort_id_for("tenant_a", "candidate_42")
    b = outbox.cohort_id_for("tenant_a", "candidate_42")
    assert a == b
    assert len(a) == 64  # sha256 hex


def test_cohort_id_differs_across_tenants(client) -> None:
    a = outbox.cohort_id_for("tenant_a", "candidate_42")
    b = outbox.cohort_id_for("tenant_b", "candidate_42")
    assert a != b


def test_cohort_id_does_not_contain_inputs(client) -> None:
    """Trivial reversibility check — the raw inputs must not appear."""
    cid = outbox.cohort_id_for("tenant_partner_co", "alice@partner.com")
    assert "tenant" not in cid
    assert "partner" not in cid
    assert "alice" not in cid
    assert "@" not in cid


# ---------------------------------------------------------------------------
# emit_score_completion
# ---------------------------------------------------------------------------


def test_emit_score_completion_writes_row(client) -> None:
    outbox.emit_score_completion(
        tenant_id="tenant_a",
        candidate_id="candidate_1",
        scorer_version="0.2.0",
        rubric_record_id="rubric-facilitator-written-feedback",
        rubric_version="0.1.0",
        rubric_owner_kind="global",
        overall_score=0.84,
        needs_human_review=False,
    )
    with SessionLocal() as db:
        rows = db.execute(select(AnalyticsScoreCompletionModel)).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.cohort_id == outbox.cohort_id_for("tenant_a", "candidate_1")
    assert row.rubric_record_id == "rubric-facilitator-written-feedback"
    assert row.overall_score == pytest.approx(0.84)


def test_emit_score_completion_creates_pending_delivery_event(client) -> None:
    outbox.emit_score_completion(
        tenant_id="tenant_a",
        candidate_id="candidate_1",
        scorer_version="0.2.0",
        rubric_record_id="rubric-facilitator-written-feedback",
        rubric_version="0.1.0",
        rubric_owner_kind="global",
        overall_score=0.84,
        needs_human_review=False,
    )

    with SessionLocal() as db:
        delivery = db.execute(select(AnalyticsDeliveryEventModel)).scalar_one()

    assert delivery.event_type == "score_completion"
    assert delivery.source_table == "analytics_score_completions"
    assert delivery.status == "pending"
    assert delivery.attempts == 0
    assert delivery.payload["cohort_id"] == outbox.cohort_id_for("tenant_a", "candidate_1")
    assert "candidate_1" not in str(delivery.payload)


def test_claim_due_delivery_events_locks_and_increments_attempts(client) -> None:
    outbox.emit_session_submission(
        tenant_id="tenant_a",
        candidate_id="candidate_1",
        case_key="welcome_kickoff",
        case_version="0.1.0",
        duration_seconds=600,
    )
    now = datetime.now(timezone.utc)

    claimed = outbox.claim_due_delivery_events(
        now=now,
        limit=5,
        lease_seconds=60,
        lock_id="shipper-1",
    )
    second_claim = outbox.claim_due_delivery_events(
        now=now,
        limit=5,
        lease_seconds=60,
        lock_id="shipper-2",
    )

    assert len(claimed) == 1
    assert second_claim == []
    event = claimed[0]
    assert event.status == "running"
    assert event.attempts == 1
    assert event.lock_id == "shipper-1"
    assert event.locked_until is not None and event.locked_until > now


def test_failed_delivery_event_retries_then_dead_letters(client) -> None:
    outbox.emit_review_override(
        tenant_id="tenant_a",
        candidate_id="candidate_1",
        override_direction="up",
        dimension_count=2,
    )
    now = datetime.now(timezone.utc)
    first = outbox.claim_due_delivery_events(
        now=now,
        limit=1,
        lease_seconds=60,
        lock_id="shipper-1",
    )[0]

    retrying = outbox.mark_delivery_failed(
        first.id,
        error="temporary exporter timeout",
        now=now,
        retry_after_seconds=30,
        max_attempts=2,
    )
    assert retrying.status == "retrying"
    assert retrying.next_attempt_at is not None
    assert retrying.next_attempt_at >= now + timedelta(seconds=30)
    assert retrying.last_error == "temporary exporter timeout"

    second = outbox.claim_due_delivery_events(
        now=now + timedelta(seconds=31),
        limit=1,
        lease_seconds=60,
        lock_id="shipper-2",
    )[0]
    failed = outbox.mark_delivery_failed(
        second.id,
        error="still down",
        now=now + timedelta(seconds=31),
        retry_after_seconds=30,
        max_attempts=2,
    )

    assert failed.status == "failed"
    assert failed.next_attempt_at is None
    assert failed.last_error == "still down"


def test_mark_delivery_delivered_records_delivery_timestamp(client) -> None:
    outbox.emit_ai_call_summary(
        tenant_id="tenant_a",
        person_id="session_1",
        agent_type="assistant",
        resolved_model="gpt-5.3-codex",
        latency_ms=123,
    )
    now = datetime.now(timezone.utc)
    event = outbox.claim_due_delivery_events(
        now=now,
        limit=1,
        lease_seconds=60,
        lock_id="shipper-1",
    )[0]

    delivered = outbox.mark_delivery_delivered(event.id, now=now + timedelta(seconds=5))

    assert delivered.status == "delivered"
    assert delivered.delivered_at == now + timedelta(seconds=5)
    assert delivered.lock_id is None
    assert delivered.locked_until is None


def test_ship_due_delivery_events_writes_dry_run_jsonl_and_marks_delivered(client, tmp_path) -> None:
    outbox.emit_session_submission(
        tenant_id="tenant_a",
        candidate_id="candidate_1",
        case_key="welcome_kickoff",
        case_version="0.1.0",
        duration_seconds=600,
    )

    result = analytics_delivery.ship_due_delivery_events(
        AnalyticsDeliveryConfig(
            mode="dry_run",
            dry_run_path=tmp_path / "analytics-delivery.jsonl",
            limit=10,
            lease_seconds=60,
            retry_after_seconds=30,
            max_attempts=3,
        ),
        lock_id="shipper-test",
    )

    assert result.claimed == 1
    assert result.delivered == 1
    assert result.failed == 0

    content = (tmp_path / "analytics-delivery.jsonl").read_text(encoding="utf-8")
    assert "session_submission" in content
    assert "candidate_1" not in content

    with SessionLocal() as db:
        row = db.execute(select(AnalyticsDeliveryEventModel)).scalar_one()
    assert row.status == "delivered"


@pytest.mark.parametrize("http_status", [None, 503])
def test_ship_due_delivery_events_retries_failed_destination(client, monkeypatch, error_logs, http_status) -> None:
    outbox.emit_review_override(
        tenant_id="tenant_a",
        candidate_id="candidate_1",
        override_direction="up",
        dimension_count=2,
    )

    def failing_sender(_config, _event) -> None:
        raise analytics_delivery.AnalyticsDeliveryError(SENTINEL)

    def fail_http(request, **kwargs):
        raise HTTPError(request.full_url, http_status, SENTINEL, {}, None)

    monkeypatch.setattr(analytics_delivery, "urlopen", fail_http)
    result = analytics_delivery.ship_due_delivery_events(
        AnalyticsDeliveryConfig(
            mode="http",
            endpoint_url="https://analytics.example/ingest",
            limit=1,
            lease_seconds=60,
            retry_after_seconds=30,
            max_attempts=3,
        ),
        sender=failing_sender if http_status is None else None,
        lock_id="shipper-test",
    )

    assert result.claimed == 1
    assert result.delivered == 0
    assert result.failed == 1

    with SessionLocal() as db:
        row = db.execute(select(AnalyticsDeliveryEventModel)).scalar_one()
    assert row.status == "retrying"
    expected = "error_class=AnalyticsDeliveryError"
    if http_status is not None:
        expected += "; provider_status=503"
    assert row.last_error == expected
    assert SENTINEL not in row.last_error
    error_logs()


def test_analytics_delivery_configuration_import_is_stdlib_only(tmp_path) -> None:
    result = subprocess.run(
        [sys.executable, "-S", "-c",
         "from app.core.analytics_delivery_config import AnalyticsDeliveryConfig; "
         "print(AnalyticsDeliveryConfig.from_env({}).mode)"],
        cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "disabled"


def test_analytics_delivery_config_requires_https_endpoint_in_production(monkeypatch) -> None:
    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_MODE", "http")
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_URL", "http://analytics.example/ingest")

    with pytest.raises(AnalyticsDeliveryConfigError, match="must be https"):
        AnalyticsDeliveryConfig.from_env()


def test_analytics_delivery_config_requires_bearer_token_in_production(monkeypatch) -> None:
    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_MODE", "http")
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_URL", "https://analytics.example/ingest")
    monkeypatch.delenv("AIW_ANALYTICS_DELIVERY_BEARER_TOKEN", raising=False)

    with pytest.raises(AnalyticsDeliveryConfigError, match="BEARER_TOKEN"):
        AnalyticsDeliveryConfig.from_env()


def test_analytics_delivery_config_accepts_bearer_token_in_production(monkeypatch) -> None:
    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_MODE", "http")
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_URL", "https://analytics.example/ingest")
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_BEARER_TOKEN", "delivery-token")

    config = AnalyticsDeliveryConfig.from_env()

    assert config.bearer_token == "delivery-token"


def test_emit_session_submission_writes_row(client) -> None:
    outbox.emit_session_submission(
        tenant_id="tenant_a",
        candidate_id="candidate_1",
        case_key="welcome_kickoff",
        case_version="0.1.0",
        duration_seconds=600,
    )
    with SessionLocal() as db:
        rows = (
            db.execute(select(AnalyticsSessionSubmissionModel)).scalars().all()
        )
    assert len(rows) == 1
    assert rows[0].case_key == "welcome_kickoff"


def test_emit_review_override_writes_row(client) -> None:
    outbox.emit_review_override(
        tenant_id="tenant_a",
        candidate_id="candidate_1",
        override_direction="up",
        dimension_count=2,
    )
    with SessionLocal() as db:
        rows = db.execute(select(AnalyticsReviewOverrideModel)).scalars().all()
    assert len(rows) == 1
    assert rows[0].override_direction == "up"


def test_emit_ai_call_summary_writes_row(client) -> None:
    outbox.emit_ai_call_summary(
        tenant_id="tenant_a",
        person_id="user_admin_1",
        agent_type="evaluator",
        resolved_model="anthropic/claude-opus-4-6",
        latency_ms=1234,
    )
    with SessionLocal() as db:
        rows = db.execute(select(AnalyticsAICallSummaryModel)).scalars().all()
    assert len(rows) == 1
    assert rows[0].resolved_model == "anthropic/claude-opus-4-6"


def test_session_submit_endpoint_emits_submission_summary_once(client, candidate_headers) -> None:
    session = create_frozen_session(status="active")
    with SessionLocal() as db:
        session_row = db.get(SessionModel, str(session.id))
        assert session_row is not None
        session_row.created_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        task_family = db.get(TaskFamilyModel, str(session.task_family_id))
        assert task_family is not None
        seeded_case_id = task_family.case_id
        case = db.get(CaseSpecModel, seeded_case_id)
        assert case is not None
        case.version = "mutated-after-session"
        case.simulator_template_id = "tpl_mutated_after_session"
        db.commit()

    first = client.post(
        f"/v1/sessions/{session.id}/submit",
        headers=candidate_headers,
        json={"final_response": "final summary"},
    )
    assert first.status_code == 200, first.text
    second = client.post(
        f"/v1/sessions/{session.id}/submit",
        headers=candidate_headers,
        json={"final_response": "final summary"},
    )
    assert second.status_code == 200, second.text

    with SessionLocal() as db:
        rows = db.execute(select(AnalyticsSessionSubmissionModel)).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.cohort_id == outbox.cohort_id_for("tenant_a", "candidate_1")
    # Submission analytics reads the session-frozen case even after the
    # authoring row changes.
    assert row.case_key == f"case:{seeded_case_id}"
    assert row.case_version == "v1"
    assert row.duration_seconds is not None
    assert row.duration_seconds >= 0


def test_human_review_override_endpoint_emits_review_override_summary(client, reviewer_headers) -> None:
    session = create_frozen_session(
        candidate_id="candidate_1",
        status="scored",
        rubric_key="delegation",
    )
    score = steps_score(session.id)
    # The review endpoint reads the score and its report.
    persist_scored_result(session.id, score, report=Report(
        session_id=session.id, score_result=score, interpretation=Interpretation(summary="fixture")))

    response = client.put(
        f"/v1/reports/{session.id}/human-review",
        headers=reviewer_headers,
        json={
            "review_status": "overridden",
            "notes_markdown": "Reviewer adjusted after evidence review.",
            "override_overall_score": 0.9,
            "dimension_overrides": {"delegation": 0.9},
        },
    )
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        rows = db.execute(select(AnalyticsReviewOverrideModel)).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.cohort_id == outbox.cohort_id_for("tenant_a", "candidate_1")
    assert row.override_direction == "up"
    assert row.dimension_count == 1


def test_litellm_completed_call_with_context_emits_ai_summary(client) -> None:
    provider = LiteLLMProvider(agent_type="assistant")
    output = provider.contextual_hint(
        "Give a bounded hint.",
        context=LLMCallContext(
            tenant_id="tenant_a",
            purpose="assistant_hint",
            session_id="session_1",
        ),
    )

    with SessionLocal() as db:
        rows = db.execute(select(AnalyticsAICallSummaryModel)).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.cohort_id == outbox.cohort_id_for("tenant_a", "session_1")
    assert row.agent_type == "assistant"
    assert row.resolved_model == output.model
    assert row.latency_ms is not None and row.latency_ms >= 1


def test_generation_with_case_context_emits_ai_summaries_for_both_codesign_calls(
    client,
) -> None:
    case = CaseSpec(
        tenant_id="tenant_a",
        title="Analytics generation case",
        scenario="Investigate a workflow bottleneck.",
        artifacts=[],
        metrics=[],
        allowed_tools=["sql_workspace"],
        simulator_block_ids=["analysis_core"],
        simulator_tool_ids=["sql_workspace"],
    )

    result = generate_from_case(case, variant_count=5)

    with SessionLocal() as db:
        rows = db.execute(select(AnalyticsAICallSummaryModel)).scalars().all()
    assert len(rows) == 2
    assert result.model_trace is not None
    assert {row.cohort_id for row in rows} == {
        outbox.cohort_id_for("tenant_a", str(case.id))
    }
    assert {row.agent_type for row in rows} == {"codesign"}
    assert {row.resolved_model for row in rows} == {result.model_trace.model}


def test_assistant_reply_with_session_context_emits_ai_summary(client) -> None:
    response = assistant_reply(
        "Can you help check my assumptions?",
        "Session context: candidate has opened the brief and run one SQL query.",
        mode="practice",
        tenant_id="tenant_a",
        session_id="session_1",
    ).response
    assert response.allowed is True

    with SessionLocal() as db:
        rows = db.execute(select(AnalyticsAICallSummaryModel)).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.cohort_id == outbox.cohort_id_for("tenant_a", "session_1")
    assert row.agent_type == "assistant"


# ---------------------------------------------------------------------------
# Aggregate endpoints
# ---------------------------------------------------------------------------


def test_analytics_endpoint_rejects_non_admin(
    client, hiring_specialist_headers
) -> None:
    resp = client.get(
        "/v1/analytics/score-completions", headers=hiring_specialist_headers
    )
    assert resp.status_code in (401, 403)


def test_analytics_endpoint_rejects_tenant_admin(client, admin_headers) -> None:
    resp = client.get(
        "/v1/analytics/score-completions",
        headers=admin_headers,
    )
    assert resp.status_code == 403


def test_operator_ai_use_summary_endpoint_returns_counts_by_model(
    client, operator_headers
) -> None:
    outbox.emit_ai_call_summary(
        tenant_id="tenant_a",
        person_id="u1",
        agent_type="evaluator",
        resolved_model="anthropic/claude-opus-4-6",
        latency_ms=900,
    )
    outbox.emit_ai_call_summary(
        tenant_id="tenant_a",
        person_id="u1",
        agent_type="evaluator",
        resolved_model="anthropic/claude-opus-4-6",
        latency_ms=1100,
    )
    outbox.emit_ai_call_summary(
        tenant_id="tenant_b",
        person_id="u2",
        agent_type="assistant",
        resolved_model="gpt-5.3-codex",
        latency_ms=500,
    )
    resp = client.get("/v1/analytics/ai-use-summary", headers=operator_headers)
    assert resp.status_code == 200
    body = resp.json()
    by_model = {item["resolved_model"]: item for item in body["items"]}
    assert by_model["anthropic/claude-opus-4-6"]["count"] == 2
    assert by_model["gpt-5.3-codex"]["count"] == 1


def test_operator_analytics_groups_are_bounded(client, operator_headers) -> None:
    for model in ("model-a", "model-b"):
        outbox.emit_ai_call_summary(
            tenant_id="tenant_a",
            person_id="u1",
            agent_type="evaluator",
            resolved_model=model,
            latency_ms=100,
        )

    response = client.get(
        "/v1/analytics/ai-use-summary",
        params={"limit": 1},
        headers=operator_headers,
    )

    assert response.status_code == 200
    assert len(response.json()["items"]) == 1


def test_operator_analytics_limit_is_validated(client, operator_headers) -> None:
    response = client.get(
        "/v1/analytics/score-completions",
        params={"limit": 0},
        headers=operator_headers,
    )

    assert response.status_code == 422
