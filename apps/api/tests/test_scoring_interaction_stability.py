from __future__ import annotations

from app.events import SCHEMA_VERSION
from app.events.scoring_evidence import scoring_evidence_projection
from app.services.ai_collaboration_signals import (
    build_ai_collaboration_timeline,
    compute_ai_collaboration_signals,
)
from app.services.scoring import _event_trace_for_prompt, compute_objective_metrics


def _event(event_type: str, position: int) -> dict:
    return {
        "id": f"event-{position}",
        "event_type": event_type,
        "payload": {"action_id": event_type},
        "stream_position": position,
        "occurred_at": f"2026-08-17T12:00:0{position}+00:00",
        "schema_version": SCHEMA_VERSION,
        "actor": "candidate",
        "producer": "session_ingest",
        "trust_class": "client_observed",
        "producer_event_id": f"interaction-{position}",
    }


def test_client_observed_interactions_do_not_move_post_r0_scoring_baseline() -> None:
    baseline = scoring_evidence_projection([])
    interactions = [
        _event("workspace_artifact_visible", 1),
        _event("workspace_artifact_closed", 2),
        _event("workspace_mode_changed", 3),
        _event("workspace_details_expanded", 4),
        _event("workspace_artifact_opened", 5),
        _event("assistant_message", 6),
    ]
    attacked = scoring_evidence_projection(interactions)

    assert attacked == baseline
    assert compute_objective_metrics(attacked) == compute_objective_metrics(baseline)
    assert compute_ai_collaboration_signals(
        attacked, "candidate memo"
    ) == compute_ai_collaboration_signals(baseline, "candidate memo")
    assert build_ai_collaboration_timeline(
        attacked, "candidate memo"
    ) == build_ai_collaboration_timeline(baseline, "candidate memo")
    assert _event_trace_for_prompt(attacked) == _event_trace_for_prompt(baseline)
