"""Run the steps_v1 scorer, persist its report and serve its feedback, then clean up a failed attempt."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.models.jobs import JobRunModel
from app.schemas.contracts import ScoreResult
from app.services.score_job_reports import ScoreMaterialization, persist_score_report
from app.services.score_job_setup import ScoreAttempt, ScoreJobInputs


def evaluate_and_persist(
    job: JobRunModel,
    inputs: ScoreJobInputs,
    attempt: ScoreAttempt,
) -> tuple[ScoreResult, ScoreMaterialization]:
    from app.services.score_run import complete_score_run

    session, session_id = inputs.session, inputs.session.id
    score_run_id = attempt.id
    resumed_report = attempt.resumed_report
    score_persisted = resumed_report is not None
    content: dict[str, Any] | None = None
    try:
        if resumed_report is not None:
            score_result, interpretation = resumed_report.score_result, resumed_report.interpretation
        else:
            from app.services.steps_scoring import score_steps

            score_result, interpretation, content = score_steps(job, inputs, score_run_id)
        private = session.policy.get("study_exit", False)
        score_result.score_run_id = UUID(score_run_id)
        score_result, materialization = persist_score_report(
            job,
            inputs,
            attempt,
            score_result,
            interpretation,
            score_persisted=score_persisted,
            private_feedback=content if private else None,
        )
        score_persisted = True
        if content is not None and not private:
            # The served instance pins the cards to this run before the session reads "scored".
            from app.services.steps_scoring import serve_steps_feedback

            serve_steps_feedback(job, session, score_result, content)
    except Exception:
        if not score_persisted:
            complete_score_run(
                tenant_id=job.tenant_id,
                session_id=str(session_id),
                run_id=score_run_id,
                status="failed",
            )
        raise

    return score_result, materialization
