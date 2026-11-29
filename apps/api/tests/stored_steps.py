"""Store a served steps_v1 result with the rows that the score job's finalize step writes (L539: the only scorer)."""


def store_steps_score(session_id: str, *, levels=None, tenant_id: str = "tenant_a") -> dict:
    """Store a steps_v1 result with its report, employer view and review item; return the result as JSON."""
    from uuid import UUID

    from app.projections import (
        PROJECTION_VERSION, employer_session_view, load_stream_slice, report_summary, stream_position_for,
    )
    from app.repositories.runtime import scoring_repository, session_repository
    from app.schemas.contracts import Interpretation, ReviewQueueItem
    from app.services.participant_identity import participant_identity_for_session
    from app.services.score_run import RubricProvenance, record_score_run
    from helpers import steps_score

    session = session_repository.get_session(UUID(session_id))
    session_repository.save_session(session.model_copy(update={"status": "scored"}))
    session = session_repository.get_session(UUID(session_id))
    raw = steps_score(session.id, levels=levels)
    run = record_score_run(tenant_id=tenant_id, session_id=session_id, scorer_version=raw.scorer_version,
                           rubric=RubricProvenance("test-rubric", raw.rubric_version, None), status="running",
                           is_current=False)
    score = raw.model_copy(update={"score_run_id": UUID(run["id"]), "objective_metrics": {"verification_steps": 1}})
    stream = load_stream_slice(session_id, tenant_id=tenant_id)
    review_item = ReviewQueueItem(session_id=session_id, tenant_id=tenant_id, reason="mandatory_review_policy",
                                  created_by="test")
    view = employer_session_view(
        stream, session=session, score_result=score, review_status="in_review",
        participant=participant_identity_for_session(session).as_projection_participant(), case=None)
    scoring_repository.finalize_score_attempt(
        tenant_id=tenant_id, session_id=session.id, run_id=run["id"], score_result=score,
        report=report_summary(stream, session=session, score_result=score,
                              interpretation=Interpretation(summary="Stored steps report.")),
        scorer_version=score.scorer_version, model_id_served=score.model_id, projection_version=PROJECTION_VERSION,
        stream_position=stream_position_for(stream), employer_session_view_payload=view.model_dump(mode="json"),
        review_item=review_item)
    return score.model_dump(mode="json")
