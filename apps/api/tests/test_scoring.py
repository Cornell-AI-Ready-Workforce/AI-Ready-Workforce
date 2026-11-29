from __future__ import annotations

from uuid import uuid4


import app.services.public_scores as public_scores
import app.services.scoring as scoring
from app.schemas.contracts import (
    EvaluatorConformance,
    ScoreResult,
)
from app.services.scoring import compute_objective_metrics
from helpers import steps_score
from session_fixture_writes import save_session_in_status


def test_cancelled_turn_count_does_not_change_ai_prompt_count() -> None:
    events = [
        {
            "event_type": "assistant_turn_started",
            "payload": {
                "assistant_turn_id": "turn-1",
                "request_message_id": "message-1",
            },
        },
        {
            "event_type": "assistant_turn_cancelled",
            "payload": {
                "assistant_turn_id": "turn-1",
                "request_message_id": "message-1",
                "cancelled_at": "2026-09-02T00:00:00Z",
                "stage": "endpoint",
            },
        },
    ]

    metrics = compute_objective_metrics(events)

    assert metrics["cancelled_turn_count"] == 1
    assert metrics["ai_prompt_count"] == 1


# Include only session event types the platform emits. Add each type with its emit site.
# Verified emit sites:
#   assistant_message / assistant_blocked -> app/api/v1/endpoints/assistant.py
#   session_submitted -> app/api/v1/endpoints/sessions.py
#   deliverable_submitted -> app/api/v1/endpoints/deliverables.py
#   verification_step_completed -> app/providers/smoke_provider.py (no FE emitter
#       since the Mark-checked button was retired in iteration 4)
#   copilot_invoked / ai_prompt_sent -> services/scoring.py +
#       scripts/assessment_run_smoke.py / scripts/staging_smoke.py
#   materials_viewed / dashboard_action -> scripts/assessment_run_smoke.py /
#       scripts/staging_smoke.py
#   copilot_output_edited / comment_theme_created -> services/demo_fixtures.py
#   changeset_* / assistant_* -> app/services/candidate_workspace.py and
#       app/services/ai_assistant_tools.py
_EMITTED_SESSION_EVENT_TYPES = {
    "sql_query_run",
    "sql_query_error",
    "python_code_run",
    "python_code_error",
    "assistant_message",
    "assistant_blocked",
    "materials_viewed",
    "dashboard_filter_applied",
    "dashboard_view_changed",
    "dashboard_annotation_added",
    "dashboard_action",
    "comment_theme_created",
    "verification_step_completed",
    "copilot_invoked",
    "copilot_output_edited",
    "session_submitted",
    "deliverable_submitted",
    "ai_prompt_sent",
    "changeset_created",
    "changeset_chat_opened",
    "changeset_superseded",
    "changeset_allowed",
    "changeset_denied",
    "changeset_applied",
    "changeset_apply_failed",
    "assistant_changeset_prepared",
    "assistant_tool_run_requested",
    "assistant_tool_run_allowed",
    "assistant_tool_run_denied",
    "assistant_tool_run_completed",
    "assistant_tool_run_failed",
    "assistant_output_staged",
}


def test_survey_signal_rubric_declares_only_emitted_evidence_signals():
    """Guard against rubric evidence signals that no session producer emits."""
    from app.services.demo_fixtures import _FIXTURE_PROFILES, ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID

    profile = _FIXTURE_PROFILES[ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID]
    declared = {
        signal
        for dimension in profile["rubric_dimensions"]
        for signal in dimension["evidence_signals"]
    }
    dead = declared - _EMITTED_SESSION_EVENT_TYPES
    assert not dead, f"survey-signal rubric declares evidence signals nothing emits: {sorted(dead)}"


def test_survey_signal_discernment_declares_python_and_sql_evidence():
    """Discernment work happens in the SQL and python workspaces, so the dimension
    must credit those run events (plus explicit verification and comment theming) —
    never a dead signal nothing emits, which would unfairly cap its coverage."""
    from app.services.demo_fixtures import _FIXTURE_PROFILES, ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID

    profile = _FIXTURE_PROFILES[ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_ID]
    discernment = next(item for item in profile["rubric_dimensions"] if item["key"] == "discernment")
    assert discernment["evidence_signals"][:4] == [
        "python_code_run",
        "sql_query_run",
        "verification_step_completed",
        "comment_theme_created",
    ]
    assert "changeset_chat_opened" in discernment["evidence_signals"]
    assert "assistant_tool_run_denied" in discernment["evidence_signals"]
    assert any(
        "empty/test rows" in point for point in discernment["evaluation_points"]
    ), discernment["evaluation_points"]


def test_cowork_objective_metrics_count_native_diligence_evidence():
    events = [
        {
            "event_type": "workspace_message_appended",
            "actor": "candidate",
            "payload": {"role": "candidate", "message_id": "ask-1"},
        },
        {
            "event_type": "workspace_message_appended",
            "actor": "assistant",
            "payload": {"role": "assistant", "message_id": "reply-1"},
        },
        {
            "event_type": "changeset_chat_opened",
            "actor": "candidate",
            "payload": {"changeset_id": "changeset-1"},
        },
        *[
            {
                "event_type": "workspace_artifact_opened",
                "actor": "candidate",
                "payload": {
                    "artifact_id": artifact_id,
                    "artifact_type": "pdf",
                    "status": "source",
                    "source_pack_id": "pack-1",
                    "material_id": artifact_id,
                },
            }
            for artifact_id in ("source-a", "source-a", "source-b", "source-b", "source-a")
        ],
        {
            "event_type": "workspace_artifact_opened",
            "actor": "candidate",
            "payload": {
                "artifact_id": "deliverable-1",
                "artifact_type": "document",
                "status": "active",
                "source_pack_id": "pack-1",
                "material_id": "deliverable-template",
            },
        },
        {
            "event_type": "artifact_revision_saved",
            "actor": "candidate",
            "payload": {"actor_type": "candidate", "artifact_id": "deliverable-1"},
        },
        {
            "event_type": "artifact_revision_saved",
            "actor": "assistant",
            "payload": {"actor_type": "candidate", "artifact_id": "deliverable-1"},
        },
        {
            "event_type": "workspace_message_appended",
            "actor": "candidate",
            "payload": {"role": "candidate", "message_id": "challenge-1"},
        },
        {
            "event_type": "changeset_denied",
            "actor": "candidate",
            "payload": {"changeset_id": "changeset-1"},
        },
        {
            "event_type": "changeset_applied",
            "actor": "system",
            "payload": {"changeset_id": "changeset-2"},
        },
    ]

    metrics = compute_objective_metrics(events)

    assert metrics["source_artifact_open_count"] == 5
    assert metrics["distinct_source_artifact_open_count"] == 2
    assert metrics["manual_revision_count"] == 1
    assert metrics["edit_after_ai_response_count"] == 1
    assert metrics["changeset_denied_count"] == 1
    assert metrics["candidate_followup_after_ai_count"] == 1
    assert metrics["cowork_ai_deliverable_applied_count"] == 1
    assert metrics["verification_steps"] == 0


def test_non_public_score_trigger_codes_include_reviewer_key_conflicts() -> None:
    assert public_scores.NON_PUBLIC_SCORE_TRIGGER_CODES == {
        "hard_constraint_content_cap",
        "judgment_annotation_pointer_invalid",
        "judgment_annotations_unavailable",
        "low_confidence",
        "reviewer_key_conflict",
        "guidance_uptake_invalid",
    }
    assert "diligence_read_only_floor" not in public_scores.NON_PUBLIC_SCORE_TRIGGER_CODES


def test_public_reads_reset_conformance_with_invalid_metadata():
    # public_score_result resets evaluator_conformance when this helper returns a reason.
    conformance = EvaluatorConformance(
        status="valid",
        evaluator_used=True,
        schema_valid=False,
        dimension_outputs_expected=2,
        dimension_outputs_valid=1,
        dimension_unrepaired_failures=1,
        holistic_output_valid=False,
        budget_exceeded=True,
    )

    reasons = scoring.evaluator_conformance_failure_reasons(conformance)
    assert "schema_valid_false" in reasons
    assert "dimension_outputs_incomplete:1/2" in reasons
    assert "dimension_unrepaired_failures:1" in reasons
    assert "holistic_output_invalid" in reasons
    assert "budget_exceeded" in reasons


def test_public_reads_reset_conformance_with_impossible_repair_lineage():
    # public_score_result resets evaluator_conformance when this helper returns a reason.
    conformance = EvaluatorConformance(
        status="valid",
        evaluator_used=True,
        schema_valid=True,
        dimension_outputs_expected=1,
        dimension_outputs_valid=1,
        dimension_repair_attempts=0,
        dimension_repair_successes=1,
        dimension_unrepaired_failures=0,
        holistic_output_valid=False,
        holistic_repair_attempted=False,
        holistic_repair_succeeded=True,
        budget_exceeded=False,
    )

    reasons = scoring.evaluator_conformance_failure_reasons(conformance)
    assert "dimension_repair_successes_exceed_attempts:1/0" in reasons
    assert "holistic_repair_success_without_attempt" in reasons
    assert "holistic_repair_success_invalid_output" in reasons


def test_public_reads_reset_conformance_with_hidden_invalid_metadata():
    # public_score_result resets evaluator_conformance when this helper returns a reason.
    conformance = EvaluatorConformance(
        status="not_applicable",
        evaluator_used=False,
        schema_valid=False,
        dimension_outputs_expected=2,
        dimension_outputs_valid=1,
        dimension_unrepaired_failures=1,
        holistic_output_valid=False,
        budget_exceeded=True,
    )

    reasons = scoring.evaluator_conformance_failure_reasons(conformance)
    assert "evaluator_metadata_without_evaluator_used" in reasons
    assert "schema_valid_false" in reasons
    assert "dimension_outputs_incomplete:1/2" in reasons
    assert "dimension_unrepaired_failures:1" in reasons
    assert "holistic_output_invalid" in reasons
    assert "budget_exceeded" in reasons


def test_public_score_result_omits_gateway_metadata_but_staff_job_keeps_it(client, admin_headers):
    from helpers import persist_scored_result
    from retired_rows import store_job
    from app.schemas.task_families import ModelInvocationTrace

    metadata = dict(gateway_call_id="gateway-call", gateway_duration_ms=1441,
                    gateway_attempted_retries=2, gateway_attempted_fallbacks=0)
    result = steps_score(uuid4()).model_copy(update={
        "llm_traces": [ModelInvocationTrace(provider="litellm", model="model", latency_ms=1600, **metadata)]})

    public_dump = public_scores.public_score_result(result).model_dump()
    assert len(public_dump["llm_traces"]) == 1
    assert not metadata.keys() & public_dump["llm_traces"][0].keys()

    # A steps_v1 score job names the run it wrote (L541).
    run_id = persist_scored_result(result.session_id, steps_score(result.session_id)).score_run_id
    job_id = store_job("score", result.session_id, request={}, result=result.model_dump(mode="json"), run_id=run_id)
    response = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers)
    assert response.status_code == 200
    traces = response.json()["result"]["llm_traces"]
    assert len(traces) == 1
    assert {key: traces[0][key] for key in metadata} == metadata


# --- WS10 A3: append-only serving semantics for persisted scores -----------


def test_get_score_serves_current_run_result_and_appends(client) -> None:
    """save_score appends per attempt; get_score returns the is_current run's row."""
    from uuid import UUID

    from helpers import create_frozen_session
    from app.repositories.runtime import scoring_repository
    from app.services.score_run import (
        RubricProvenance,
        complete_score_run,
        record_score_run,
    )

    session = create_frozen_session(candidate_id="candidate_serving")
    save_session_in_status(
        session.model_copy(update={"status": "submitted"})
    )
    session_id = session.id
    rubric = RubricProvenance(
        rubric_record_id="r1",
        version="1.0",
        owner_tenant_id=None,
    )

    def _attempt(levels: dict[str, int]) -> ScoreResult:
        run = record_score_run(
            tenant_id="tenant_a",
            session_id=str(session_id),
            scorer_version="0.2.0",
            rubric=rubric,
            status="running",
            is_current=False,
        )
        result = steps_score(session_id, levels=levels).model_copy(update={"score_run_id": UUID(run["id"])})
        scoring_repository.save_score(result)
        complete_score_run(
            tenant_id="tenant_a",
            session_id=str(session_id),
            run_id=run["id"],
            status="completed",
        )
        return result

    first = _attempt({"delegation": 3, "description": 3, "discernment": 3, "diligence": 2})
    served = scoring_repository.get_score(session_id)
    assert served is not None and served.id == first.id

    second = _attempt({"delegation": 5, "description": 4, "discernment": 4, "diligence": 4})
    served = scoring_repository.get_score(session_id)
    assert served is not None
    assert served.id == second.id
    assert served.overall_score == 0.85
    assert str(served.score_run_id) == str(second.score_run_id)
