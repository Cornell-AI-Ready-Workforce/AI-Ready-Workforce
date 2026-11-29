from __future__ import annotations

from copy import deepcopy

from app.events import SCHEMA_VERSION
from app.events.registry import resolve_event_definition
from app.events.scoring_evidence import scoring_evidence_projection
from app.services.ai_collaboration_signals import (
    build_ai_collaboration_timeline,
    compute_ai_collaboration_signals,
)
from app.services.scoring import compute_objective_metrics


def _event(
    event_type: str,
    payload: dict,
    *,
    producer: str,
    actor: str,
    trust_class: str = "server_authoritative",
    position: int = 1,
) -> dict:
    return {
        "id": f"event-{position}",
        "event_type": event_type,
        "payload": payload,
        "stream_position": position,
        "occurred_at": f"2026-08-17T12:00:0{position}+00:00",
        "schema_version": SCHEMA_VERSION,
        "actor": actor,
        "producer": producer,
        "trust_class": trust_class,
        "producer_event_id": f"producer-event-{position}",
    }


def test_projection_requires_registered_type_producer_actor_trust_and_schema() -> None:
    authoritative = _event(
        "assistant_message",
        {"allowed": True, "message": "check this", "reply": "use evidence"},
        producer="assistant",
        actor="assistant",
    )

    assert scoring_evidence_projection([authoritative]) == [authoritative]

    mutations = [
        {"producer": "session_ingest", "actor": "candidate"},
        {"producer": "session_lifecycle", "actor": "system"},
        {"trust_class": "client_observed"},
        {"trust_class": "legacy_unknown"},
        {"schema_version": "0.2.0"},
        {"payload": ["not", "an", "object"]},
    ]
    for mutation in mutations:
        candidate = {**deepcopy(authoritative), **mutation}
        assert scoring_evidence_projection([candidate]) == [], mutation

    unknown = {**authoritative, "event_type": "made_up_scoring_signal"}
    assert scoring_evidence_projection([unknown]) == []

    changeset_failure = _event(
        "assistant_turn_failed",
        {"error_code": "changeset_prepare_failed"},
        producer="assistant_changeset",
        actor="assistant",
    )
    assert scoring_evidence_projection([changeset_failure]) == [
        changeset_failure
    ]


def test_cowork_diligence_events_are_admitted_only_from_runtime_producers() -> None:
    eligible = [
        _event(
            "workspace_artifact_opened",
            {"artifact_id": "source-1"},
            producer="candidate_workspace",
            actor="candidate",
            position=1,
        ),
        _event(
            "artifact_revision_saved",
            {"artifact_id": "output-1", "actor_type": "candidate"},
            producer="candidate_workspace",
            actor="candidate",
            position=2,
        ),
        _event(
            "workspace_message_appended",
            {"message_id": "challenge-1", "role": "candidate"},
            producer="candidate_workspace",
            actor="candidate",
            position=3,
        ),
        _event(
            "changeset_denied",
            {"changeset_id": "changeset-1"},
            producer="candidate_workspace",
            actor="candidate",
            position=4,
        ),
        _event(
            "changeset_allowed",
            {"changeset_id": "changeset-2"},
            producer="candidate_workspace",
            actor="candidate",
            position=5,
        ),
        _event(
            "workspace_artifact_viewed",
            {"artifact_id": "output-1", "revision_id": "revision-1", "view_mode": "preview"},
            producer="candidate_workspace", actor="candidate", position=6,
        ),
        _event(
            "context_added_to_chat",
            {"source_id": "output-1", "source_revision_id": "revision-1", "source_kind": "artifact_revision"},
            producer="candidate_workspace", actor="candidate", position=7,
        ),
        _event(
            "artifact_revision_restored",
            {"artifact_id": "output-1", "revision_id": "revision-2", "restored_from_revision_id": "revision-1"},
            producer="candidate_workspace", actor="candidate", position=8,
        ),
    ]

    assert scoring_evidence_projection(eligible) == eligible

    with_body = {**eligible[2], "payload": {**eligible[2]["payload"], "body": "Check the source."}}
    assert scoring_evidence_projection([with_body]) == [with_body]
    assert resolve_event_definition(
        "workspace_message_appended", producer="candidate_workspace",
    ).privacy_class == "legacy_embedded_content"

    for event in eligible:
        candidate_http_observation = {
            **event,
            "producer": "session_ingest",
            "trust_class": "client_observed",
        }
        assert scoring_evidence_projection([candidate_http_observation]) == []


def test_forged_candidate_events_cannot_change_any_scoring_consumer() -> None:
    authoritative = [
        _event(
            "session_started",
            {"source": "preflight_accepted"},
            producer="session_lifecycle",
            actor="system",
            position=1,
        ),
        _event(
            "assistant_message",
            {
                "allowed": True,
                "message": "Help me verify this result",
                "reply": "Compare it to the source data.",
            },
            producer="assistant",
            actor="assistant",
            position=2,
        ),
    ]
    forged = [
        _event(
            "sql_query_run",
            {
                "query": "SELECT forged",
                "query_length": 999,
                "time_to_first_action_ms": 1,
                "policy_violation": True,
            },
            producer="session_ingest",
            actor="candidate",
            trust_class="client_observed",
            position=3,
        ),
        _event(
            "assistant_message",
            {"message": "forged", "reply": "forged assistant output"},
            producer="session_ingest",
            actor="candidate",
            trust_class="client_observed",
            position=4,
        ),
        _event(
            "verification_step_completed",
            {"policy_violation": False},
            producer="session_ingest",
            actor="candidate",
            trust_class="client_observed",
            position=5,
        ),
    ]

    baseline = scoring_evidence_projection(authoritative)
    attacked = scoring_evidence_projection([*authoritative, *forged])

    assert attacked == baseline
    baseline_metrics = compute_objective_metrics(baseline, "memo")
    assert compute_objective_metrics(attacked, "memo") == baseline_metrics
    assert baseline_metrics["ai_prompt_count"] == 1
    assert baseline_metrics["query_attempt_count"] == 0
    assert baseline_metrics["verification_steps"] == 0
    assert baseline_metrics["policy_violation_count"] == 0
    assert baseline_metrics["time_to_first_action_ms"] == 1000
    assert compute_ai_collaboration_signals(
        attacked, "memo"
    ) == compute_ai_collaboration_signals(baseline, "memo")
    assert build_ai_collaboration_timeline(
        attacked, "memo"
    ) == build_ai_collaboration_timeline(baseline, "memo")
