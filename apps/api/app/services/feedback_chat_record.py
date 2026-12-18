"""The chat record of the served feedback run, split from feedback_chat for its size baseline."""
from app.repositories.runtime import scoring_repository
from app.repositories.score_run_results import AmbiguousScoreResult
from app.schemas.score_protocols import StepsSessionRecord


def _session_record(session_id, *, tenant_id, served, db=None):
    # L161: read the run that produced the served feedback, never the latest report.
    run_id = served[0].get("score_run_id")
    if run_id is None:
        raise ValueError("feedback_chat_served_run_unknown")
    # L539: a retired served row raises ScoringProtocolRetiredError here.
    try:
        score = scoring_repository.get_score_for_run(session_id, run_id, db=db)
    except AmbiguousScoreResult as error:
        # The chat open and reply paths handle invalid records by their public code.
        raise ValueError(str(error)) from error
    if score is None or not isinstance(score.session_record, StepsSessionRecord):
        return None
    from app.services.steps_chat import steps_chat_record
    return steps_chat_record(score, tenant_id=tenant_id, session_id=session_id, served=served, db=db)
