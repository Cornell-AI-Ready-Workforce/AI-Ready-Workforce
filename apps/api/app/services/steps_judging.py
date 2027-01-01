"""Prepare once, reuse each bound dimension, and persist new dimensions immediately."""

from contextvars import copy_context
from functools import partial
import json
import logging
from typing import Any

from aiw_scoring.engine_api import (
    check_facts, facts_overlay, prepare_session, project_dimension, restore_dimension, score_session,
)

from app.services.score_publication import write_feedback_cards
from app.services import steps_checkpoint_store as checkpoints
from app.services.steps_checkpoint_binding import binding_manifest, evidence_digest

logger = logging.getLogger(__name__)


def judge_steps(*, job: Any, inputs: Any, run_id: str, resolved: Any, records: Any, task1: Any,
                prior: Any, pins: dict, engine_sha: str, wording: Any, context: Any, order: Any) -> Any:
    from app.services import steps_scoring as steps
    from app.services.assessment_runs import _session_feedback_condition

    transport = steps.open_steps_transport(context=context)
    effective = check_facts(resolved.rubric, records.task, resolved.facts[records.task], facts_overlay(resolved.rubric.binding))
    prepared = prepare_session(records, rubric=resolved.rubric, effective=effective, dimension_order=order, task1=task1)
    no_cards = not write_feedback_cards(
        feedback_condition=_session_feedback_condition(inputs.session), attempt_index=records.task,
    )
    evidence = ({"cards": "not_served"} if no_cards else
                steps.cards_evidence(inputs.session.instrument_snapshot, records, resolved.facts[records.task]))
    binding = binding_manifest(job=job, inputs=inputs, prepared=prepared, effective=effective, wording=wording,
                             records=records, task1=task1, prior=prior, pins=pins, engine_sha=engine_sha,
                             route=transport.route, evidence=evidence,
                             writing=steps.writing_standard(resolved.rubric.description_any_time),
                             any_time=resolved.rubric.description_any_time,
                             rewrite=steps.CARD_REWRITE_REQUEST, judge_effort=steps.JUDGE_EFFORT, card_effort=steps.CARDS_EFFORT)
    protected = evidence_digest(records, task1)
    restore = partial(restore_dimension, rubric=resolved.rubric, prepared=prepared, facts=effective)
    restored = checkpoints.load(job, run_id, binding, protected, restore)
    principal_context = copy_context()

    def accepted(dimension: str, cell: dict) -> None:
        try:
            payload = project_dimension(dimension, cell, rubric=resolved.rubric, prepared=prepared, facts=effective)
        except Exception:
            # Only this pure optional projection may fail without changing the live score.
            # Persistence and ownership failures below still propagate.
            payload = None
        principal_context.copy().run(checkpoints.save, job, run_id, binding, protected, dimension, payload)
        if payload is None:
            logger.warning(json.dumps(dict(event="steps_checkpoint_projection_skipped", tenant_id=job.tenant_id,
                session_id=job.target_id, job_id=job.id, score_run_id=run_id, dimension=dimension,
                code="steps_checkpoint_projection_invalid")))

    scored = None
    try:
        scored = score_session(
            records, facts=resolved.facts[records.task], rubric=resolved.rubric, scenario_id=resolved.scenario_id,
            transport=transport, model=transport.route, reasoning_effort=steps.JUDGE_EFFORT, dimension_order=order,
            task1=task1, sleep=transport.sleep, budget=None, control=None,
            observe_call=partial(steps._observe_call, context), prepared=prepared, restored=restored,
            on_validated=accepted, dimensions=order,
        )
    finally:
        rows = [row for run in scored.runs.values() for row in run.stages] if scored is not None else []
        steps._record_calls(context, transport, steps.JUDGE_EFFORT, rows)
    failed = [f"{dim}:{scored.runs[dim].failure}" for dim in order if scored.cells[dim] is None]
    if failed:
        raise RuntimeError("steps_judge_failed:" + ",".join(failed))
    return scored, transport.route
