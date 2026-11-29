"""Current-format failed score-run fixtures for the requeue history contract."""

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import ScoreRunModel
from app.models.events import EventLogModel
from app.services.score_run import RubricProvenance, record_score_run
from app.services.steps_checkpoint_binding import EVENT_BOUNDARY_VERSION


def failed_steps_score_runs(session_id, job_id, attempts):
    runs = [record_score_run(
        tenant_id="tenant_a", session_id=session_id, scorer_version="test",
        rubric=RubricProvenance("r1", "1.0", None), status="failed", is_current=False,
        job_id=job_id, job_attempt=attempt,
    ) for attempt in attempts]
    with SessionLocal.begin() as db:
        boundary = max(db.scalars(select(EventLogModel.stream_position).where(
            EventLogModel.tenant_id == "tenant_a", EventLogModel.session_id == session_id)), default=0)
        for run in runs:
            db.get(ScoreRunModel, run["id"]).judge_checkpoint_provenance = {
                "event_boundary_version": EVENT_BOUNDARY_VERSION, "event_boundaries": {session_id: boundary},
            }
    return runs
