"""The async oral-defense session that a slide-readout submit creates."""

from app.schemas.sessions import Session
from app.services.instrument_snapshot import with_session_scoring_policy
from app.services.retired_score_guard import refuse_retired_snapshot


def build_defense_session(existing: Session) -> Session:
    """Build the defense session of a submitted source session.

    The submit saves it with save_session, which skips insert_launch_session and its refusal, so a
    source session frozen on a retired protocol refuses here (L541).
    """
    refuse_retired_snapshot(existing.instrument_snapshot)
    updated_policy = dict(existing.policy)
    updated_policy.update(
        {
            "case_stage": "defense",
            "source_session_id": str(existing.id),
            "oral_defense_required": True,
            "oral_required_clip_types": ["presentation", "follow_up_1", "follow_up_2"],
            "oral_weight": 0.2,
            "time_limit_minutes": 20,
        }
    )
    return Session(
        tenant_id=existing.tenant_id,
        task_family_id=existing.task_family_id,
        candidate_id=existing.candidate_id,
        policy=updated_policy,
        instrument_snapshot=with_session_scoring_policy(
            existing.instrument_snapshot,
            updated_policy,
        ),
        simulation_spec_id=existing.simulation_spec_id,
        simulation_spec_version=existing.simulation_spec_version,
        tool_version_at_decision=existing.tool_version_at_decision,
        notice_delivered_at=existing.notice_delivered_at,
    )
