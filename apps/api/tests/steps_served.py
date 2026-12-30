"""Score and serve a synthetic steps_v1 result the way the steps score job does (L539: the only scorer)."""

from uuid import UUID

from aiw_scoring.binding_resolution import shipped_pins

from app.repositories.runtime import session_repository
from app.schemas.contracts import Interpretation, Report, ScoreResult
from app.services.assessment_runs import _steps_prior_record, _session_feedback_condition
from app.services.feedback_instances import serve_feedback_instance
from app.services.steps_binding import resolve_session_binding, unit_wording
from app.services.steps_feedback import steps_content
from app.services.steps_wording import steps_wording
from helpers import persist_scored_result, steps_score
from steps_unit import envelope


def serve_steps(session_id, *, levels=None, tenant_id="tenant_a") -> ScoreResult:
    """Persist a served steps_v1 result; serve its content unless it is a self_reflection Task 1.

    A session with policy.source_session_id is Task 2: its content compares the served Task 1 record.
    """
    session_uuid = UUID(str(session_id))
    raw = steps_score(session_uuid, levels=levels)
    score = persist_scored_result(session_uuid, raw, tenant_id=tenant_id, report=Report(
        session_id=session_uuid, score_result=raw, interpretation=Interpretation(summary="Synthetic summary."),
    ))
    session = session_repository.get_session(session_uuid)
    assert session is not None
    condition = _session_feedback_condition(session)
    task = 2 if session.policy.get("source_session_id") else 1
    if task == 1 and condition == "self_reflection":
        return score
    rubric = resolve_session_binding(envelope({"scoring_binding": shipped_pins("study1")})).rubric
    content = steps_content(
        score, None, task=task, prior=_steps_prior_record(session) if task == 2 else None, rubric=rubric,
        feedback_condition=condition, improvement_bonus=bool(session.policy.get("improvement_bonus", False)),
        task1_only=False, wording=steps_wording(
            unit_wording(session.instrument_snapshot),
            library_questions=resolve_session_binding(session.instrument_snapshot).library_questions,
        ),
    )
    serve_feedback_instance(session_id=session_uuid, tenant_id=tenant_id, score=score, feedback_condition=condition,
                            content=content)
    return score
