from __future__ import annotations

from app.schemas.contracts import ScoreResult
from app.schemas.sessions import Session
from app.schemas.task_families import TaskFamily


def review_queue_reason(score_result: ScoreResult, session: Session, task_family: TaskFamily | None) -> str:
    if score_result.needs_human_review:
        return "score_flagged_for_human_review"
    return "mandatory_review_policy"
