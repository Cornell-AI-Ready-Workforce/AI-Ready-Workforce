"""Review and persist score reports, then complete session materialization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.models.jobs import JobRunModel
from app.projections import (
    PROJECTION_VERSION,
    employer_session_view,
    load_stream_slice,
    report_summary,
    stream_position_for,
)
from app.projections.stream import StreamSlice
from app.schemas.contracts import (
    AiCollaborationTimelineEntry,
    Interpretation,
    ReviewQueueItem,
    ScoreResult,
)
from app.schemas.sessions import (
    Session,
)
from app.services.ai_collaboration_signals import build_ai_collaboration_timeline
from app.services.analytics_events import emit_score_completed
from app.services.context_injection import append_context_trace
from app.services.employer_read_models import _review_status_for_session
from app.services.evaluation_job_support import _raw_content_opted_in
from app.services.oral_responses import oral_metrics
from app.services.participant_identity import ParticipantIdentity, participant_identity_for_session
from app.repositories.runtime import scoring_repository
from app.services.review_policy import review_queue_reason
from app.services import score_job_lifecycle
from app.services.score_job_setup import ScoreAttempt, ScoreJobInputs
from app.services.scoring import (
    assert_evaluator_conformance,
    assert_report_evaluator_conformance,
)


@dataclass(frozen=True)
class ScoreMaterialization:
    stream: StreamSlice
    review_item: ReviewQueueItem | None
    participant: ParticipantIdentity
    stream_position: int | None


def persist_score_report(
    job: JobRunModel,
    inputs: ScoreJobInputs,
    attempt: ScoreAttempt,
    score_result: ScoreResult,
    interpretation: Interpretation,
    *,
    score_persisted: bool,
    private_feedback: dict[str, Any] | None = None,
) -> tuple[ScoreResult, ScoreMaterialization]:
    from app.services.jobs import _now

    session, session_id, events = inputs.session, inputs.session.id, inputs.events
    score_input, full_stream = inputs.projected.score_input, inputs.full_stream
    score_job_lifecycle._persist_score_job_stage(job, "reviewing")
    score_result.objective_metrics.update(oral_metrics(session_id))
    # AEDT-prep: snapshot session-level audit columns onto the ScoreResult so
    # downstream auditors can reconstruct decisions without joining back to
    # the session row (which can be re-issued, archived, or repolicy'd).
    score_result.tool_version_at_decision = session.tool_version_at_decision
    score_result.notice_delivered_at = session.notice_delivered_at
    # The AI-collaboration story is computed now, while the submitted memo is
    # still available — retention can clear raw inputs after scoring.
    score_result.ai_collaboration_timeline = [
        AiCollaborationTimelineEntry.model_validate(entry)
        for entry in build_ai_collaboration_timeline(
            events,
            score_input,
            workspace_revisions=full_stream.artifact_revisions,
        )
    ]
    assert_evaluator_conformance(score_result)
    review_item = None
    if not session.is_preview:
        queue_reason = review_queue_reason(score_result, session, None)
        review_item = ReviewQueueItem(
            session_id=session_id,
            tenant_id=job.tenant_id,
            reason=queue_reason,
            created_by=job.created_by,
            created_at=_now(),
            updated_at=_now(),
        )
    materialization_stream = load_stream_slice(session_id, tenant_id=job.tenant_id)
    report = report_summary(
        materialization_stream,
        session=session,
        score_result=score_result,
        interpretation=interpretation,
    )
    assert_report_evaluator_conformance(report)
    participant_identity = participant_identity_for_session(session)
    employer_view = employer_session_view(
        materialization_stream,
        session=session,
        score_result=score_result,
        review_status=_review_status_for_session(
            session_id,
            review_queue_status=(review_item.status if review_item is not None else None),
        ),
        participant=participant_identity.as_projection_participant(),
        case=None,
    )
    projection_stream_position = stream_position_for(materialization_stream)
    # One unit of work: insert the result, upsert the report, demote prior
    # runs, and promote this run to current — atomically, under a session
    # lock. Consumers never see the report ahead of the is_current flip.
    if not score_persisted:
        score_result = scoring_repository.finalize_score_attempt(
            tenant_id=job.tenant_id,
            session_id=session_id,
            run_id=attempt.id,
            score_result=score_result,
            report=report,
            scorer_version=score_result.scorer_version,
            model_id_served=score_result.model_id,
            projection_version=PROJECTION_VERSION,
            stream_position=projection_stream_position,
            employer_session_view_payload=employer_view.model_dump(mode="json"),
            review_item=review_item,
            fence=lambda db: _checkpoint_finalize(db, job, attempt.id, private_feedback),
        )
    return score_result, ScoreMaterialization(
        materialization_stream,
        review_item,
        participant_identity,
        projection_stream_position,
    )


def complete_score_session(
    job: JobRunModel,
    inputs: ScoreJobInputs,
    attempt: ScoreAttempt,
    score_result: ScoreResult,
    materialization: ScoreMaterialization,
) -> dict[str, Any]:
    from app.services.jobs import _audit_system, _now

    session, session_id, mode = inputs.session, inputs.session.id, inputs.mode
    rubric, template_id = inputs.rubric, attempt.template_id
    materialization_stream, review_item = materialization.stream, materialization.review_item
    participant_identity, projection_stream_position = materialization.participant, materialization.stream_position
    from app.services.assessment_runs import persist_assessment_scored

    persist_assessment_scored(
        session_id,
        tenant_id=job.tenant_id,
        scored_at=score_result.scored_at,
        score_job_id=job.id,
    )
    if not session.is_preview:
        emit_score_completed(
            session=session,
            score_result=score_result,
            rubric=rubric,
            rubric_owner_tenant_id=attempt.rubric_owner_tenant_id,
        )
    append_context_trace(
        session_id=session_id,
        tenant_id=job.tenant_id,
        agent_type="evaluator",
        actor_role="system",
        mode="assessment",
        context_keys=[
            "frozen_instrument",
            "task_rubric",
            "session_events",
            "candidate_capability_manifest",
        ],
        policy_version=None,
    )

    updated_session_payload = {**session.model_dump(mode="json"), "status": "scored"}
    pending_scoring_input_cleared = False
    if not _raw_content_opted_in(session) and updated_session_payload.get("final_response") not in (None, ""):
        updated_session_payload["final_response"] = None
        pending_scoring_input_cleared = True
    updated_session_payload["updated_at"] = _now().isoformat()
    updated_session = Session.model_validate(updated_session_payload)
    completed_employer_view = employer_session_view(
        materialization_stream,
        session=updated_session,
        score_result=score_result,
        review_status=_review_status_for_session(
            session_id,
            review_queue_status=(review_item.status if review_item is not None else None),
        ),
        participant=participant_identity.as_projection_participant(),
        case=None,
    )

    _audit_system(
        job.tenant_id,
        "score",
        "session",
        str(session_id),
        {
            "model_id": score_result.model_id,
            "scorer_version": score_result.scorer_version,
            "mode": mode,
            "template_id": template_id,
            "pending_scoring_input_cleared": pending_scoring_input_cleared,
        },
    )
    scoring_repository.finalize_score_session_materialization(
        tenant_id=job.tenant_id,
        expected_session=session,
        fence=lambda db: _checkpoint_finish(db, job, attempt.id),
        completed_session=updated_session,
        employer_session_view_payload=completed_employer_view.model_dump(mode="json"),
        projection_version=PROJECTION_VERSION,
        stream_position=projection_stream_position,
    )
    return score_result.model_dump(
        mode="json",
        exclude={"adaptive_feedback_pair", "session_record"},
    )


def _checkpoint_finalize(db: Any, job: JobRunModel, run_id: str, private_feedback: dict[str, Any] | None) -> None:
    from app.models.entities import ScoreRunModel
    from app.repositories.feedback_content import retain_feedback_content
    from app.services.steps_checkpoint_store import finalize
    run = db.get(ScoreRunModel, run_id)
    if run is not None:
        finalize(db, job, run)
        if private_feedback is not None:
            # The score and private cards commit together. No served instance or chat entitlement.
            retain_feedback_content(db, tenant_id=job.tenant_id, session_id=run.session_id,
                                    instance_id=run_id, content=private_feedback)


def _checkpoint_finish(db: Any, job: JobRunModel, run_id: str) -> None:
    from app.services.steps_checkpoint_store import finish_publication
    finish_publication(db, job=job, run_id=run_id)
