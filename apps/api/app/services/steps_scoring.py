"""The steps_v1 score job computes levels, then writes feedback.

steps_records reads the session records and, for Task 2, the Task 1 context. The engine
scores the four dimensions or the unit's subset (L760) at high effort (L320). The job
deadline bounds every attempt. A missing judge answer fails the job with steps_judge_failed, which
the worker retries. The record pins the 6 shas of the session's binding (unit_pins of its
scoring unit, or of the package binding for a session without a unit), the engine commit
(AIW_GIT_SHA, 12 characters) and the route, under the session's version label (L537). The
labels recovery_day_v1 and recovery_day_v2 name their Recovery Day pins, so other pins
under either label are refused. After merging engine and unit wording, a tiered step without
a question or phrase is refused before any call. The skill writers use medium effort.
A failed writer call uses the remaining attempts. On the last attempt or at the deadline,
finished writers survive. With no finished writer, the score job retains its levels on the
last attempt and the private job fails. Failed checks alone never retry the job. A self_reflection
Task 1 skips cards. A transfer study exit keeps its cards private. Each gateway reply that names its model leaves one
llm_calls row without prompt or answer text, so no certainty or confidence value reaches
llm_calls. The row is priced from its token counts with the LIVE provider's catalog.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Mapping
from dataclasses import replace
from functools import partial
from typing import Any, cast

from aiw_scoring.engine_api import (
    CardsError,
    CardsPayload,
    SessionRecords,
    item_names,
    session_dimension_order,
    session_entry,
    source_title,
    step_tiers,
    unit_pins,
    write_cards,
)
from sqlalchemy import select

from app.content.file_extensions import KNOWN_FILE_EXTENSIONS
from app.core.config import get_settings
from app.db.llm_call_records import record_llm_call
from app.models.entities import ScoreRunModel
from app.models.jobs import JobRunModel
from app.providers.litellm_provider import LLMCostEstimate, _extract_llm_cost
from app.providers.llm_call_context import JobRuntimeExceeded, LLMCallContext
from app.repositories.runtime import scoring_repository
from app.schemas.contracts import Interpretation, Report, ScoreResult
from app.schemas.score_protocols import (
    STEPS_CONFIDENCE,
    STEPS_DIMENSIONS,
    STEPS_NEEDS_HUMAN_REVIEW,
    StepsDimension,
    StepsPins,
    StepsSessionRecord,
    steps_scores,
)
from app.schemas.sessions import Session
from app.services.feedback_assistant import CARD_REWRITE_REQUEST
from app.services.score_publication import feedback_required, write_feedback_cards
from app.services.feedback_instances import first_served_feedback, serve_feedback_instance
from app.services.feedback_labels import feedback_labels_from_snapshot
from app.services.feedback_prose import writing_standard
from app.services.session_evidence import document_text, feedback_field_limits
from app.services.steps_binding import (
    RECOVERY_DAY_PINS, resolve_session_binding, session_version_label, unit_dimensions, unit_wording,
)
from app.services.steps_feedback import steps_content
from app.services.steps_records import steps_packet_inputs
from app.services.steps_smoke_transport import SmokeStepsTransport
from app.services.steps_transport import StepsTransport, open_steps_transport
from app.services.steps_wording import StepsWording, steps_wording

logger = logging.getLogger(__name__)

JUDGE_EFFORT = "high"
CARDS_EFFORT = "medium"
# The scorer_version of a steps_v1 row: an engine commit sha.
ENGINE_SHA = re.compile("[0-9a-f]{7,32}")


def steps_engine_sha() -> str:
    """The engine commit of this build: the first 12 characters of AIW_GIT_SHA."""
    sha = (get_settings().git_sha or "").strip()[:12]
    if not ENGINE_SHA.fullmatch(sha):
        raise ValueError("steps_engine_sha_missing")
    return sha


def _plain_title(title: str) -> str:
    # A source title without a known file extension, with underscores and hyphens read as spaces.
    stem, dot, suffix = title.rpartition(".")
    plain = stem if dot and suffix.strip().lower() in KNOWN_FILE_EXTENSIONS else title
    return " ".join(plain.replace("_", " ").replace("-", " ").split()) or title


def cards_evidence(instrument: Mapping[str, Any], records: SessionRecords, facts: Mapping[str, Any]) -> dict[str, Any]:
    """The S10 evidence of writer B: the brief, the labels, each source with its seed text, and
    the final files of the first submission with their flow_config role."""
    sources = []
    for artifact in sorted((row for row in records.artifacts if row["status"] == "source"), key=lambda row: row["title"]):
        seed = next((row for row in records.artifact_revisions if row["artifact_id"] == artifact["artifact_id"]
                     and row["creation_reason"] == "system_seed"), None)
        if seed is None or seed["content"] is None:
            raise ValueError("steps_evidence_source_missing")
        title = source_title(artifact["title"])
        sources.append(dict(source_id=artifact["artifact_id"], title=title, plain_title=_plain_title(title),
                            text=document_text(seed["content"], metadata=seed.get("metadata"))))
    if not {source_title(row["title"]) for row in facts["sources"]} <= {row["title"] for row in sources}:
        raise ValueError("steps_evidence_source_missing")
    roles = (instrument.get("flow_config") or {}).get("deliverable_roles") or {}
    submitted = next((row for row in records.events if row["event_type"] == "session_submitted"), None)
    revisions = {row["revision_id"]: row for row in records.artifact_revisions}
    final_files = []
    for item in ((submitted or {}).get("payload") or {}).get("workspace_deliverables") or []:
        role = roles.get(item["deliverable_key"])
        if role is None:
            raise ValueError("steps_evidence_role_missing")
        final = dict(slot_id=item["deliverable_key"], revision_id=item["revision_id"], role=role)
        if item["revision_id"] in revisions:
            final.update(feedback_field_limits(revisions[item["revision_id"]]))
        final_files.append(final)
    return dict(task_prompt=str(instrument["task_prompt"]), feedback_labels=feedback_labels_from_snapshot(dict(instrument)),
                sources=sources, final_files=final_files)


def _observe_call(context: LLMCallContext, dimension: str, stage: str, nonce: str) -> None:
    logger.info(json.dumps({"event": "steps_call_context", **context.as_log_dict(),
                            "dimension": dimension, "stage": stage, "nonce": nonce}))


def _record_calls(context: LLMCallContext, transport: StepsTransport | SmokeStepsTransport, effort: str,
                  rows: list[dict]) -> None:
    """One llm_calls row per gateway reply that names its model, with the engine row's dimension."""
    dimensions = {row["nonce"]: row["dimension"] for row in rows}
    stages = {row["nonce"]: row.get("stage") for row in rows}
    for call in transport.records():
        if call.model_served is None:
            continue
        tokens = (call.prompt_tokens, call.completion_tokens)
        usage: dict[str, Any] = {"prompt_tokens": call.prompt_tokens, "completion_tokens": call.completion_tokens}
        if call.cost_reasoning_tokens is not None:
            usage["completion_tokens_details"] = {"reasoning_tokens": call.cost_reasoning_tokens}
        cost = (_extract_llm_cost({"model": call.model_served, "usage": usage}, request_params={})
                if None not in tokens else LLMCostEstimate(None, "unpriced", None, None))
        record_llm_call(
            agent_type="evaluator", provider="litellm", model_id_called=call.route, model_id_served=call.model_served,
            context=replace(context, dimension=dimensions.get(call.nonce, call.dimension)), request_fingerprint=call.nonce,
            request_params={"route": call.route, "reasoning_effort": effort, "timeout_seconds": call.timeout_seconds,
                            "http_status": call.status, "reasoning_tokens": call.cost_reasoning_tokens},
            stage=stages.get(call.nonce),
            raw_response_body="", latency_ms=int((call.ended_at - call.started_at).total_seconds() * 1000),
            prompt_tokens=call.prompt_tokens, completion_tokens=call.completion_tokens,
            first_chunk_ms=call.first_chunk_ms, first_output_ms=call.first_output_ms,
            cached_tokens=call.cached_tokens, reasoning_tokens=call.reasoning_tokens,
            total_tokens=None if None in tokens else sum(t for t in tokens if t is not None), gateway_call_id=call.call_id,
            cost_usd=cost.cost_usd, cost_source=cost.cost_source, priced_model_id=cost.priced_model_id,
            pricing_catalog_version=cost.pricing_catalog_version,
        )


def _write_cards(scored: Any, resolved: Any, records: SessionRecords, instrument: Mapping[str, Any],
                 context: LLMCallContext, job: JobRunModel, wording: StepsWording, *,
                 panel_study: bool = False) -> CardsPayload | None:
    facts = resolved.facts[records.task]
    evidence = cards_evidence(instrument, records, facts)
    context = replace(context, purpose="steps_cards")
    transport = open_steps_transport(context=context)
    rows: list[dict] = []
    try:
        cards = write_cards(
            scored, rubric=resolved.rubric, facts=scored.facts, evidence=evidence, panel_study=panel_study,
            step_questions=wording.questions, transport=transport,
            model=transport.route, reasoning_effort=CARDS_EFFORT,
            writing_standard=writing_standard(resolved.rubric.description_any_time),
            card_rewrite_request=CARD_REWRITE_REQUEST, sleep=transport.sleep, record=rows.append,
            observe_call=partial(_observe_call, context),
            last_attempt=job.attempt_count >= job.max_attempts, deadline_errors=(JobRuntimeExceeded,),
        )
        if cards.failure_code:
            logger.warning("steps_cards_failed error_code=%s job_id=%s session_id=%s",
                           cards.failure_code, context.job_id, context.session_id)
        return cards
    except CardsError as exc:
        code = str(exc).partition(":")[0]
        if code == "cards_call_failed" and job.attempt_count < job.max_attempts:
            raise RuntimeError(f"steps_{exc}") from exc
        logger.warning("steps_cards_failed error_code=%s job_id=%s session_id=%s",
                       code, context.job_id, context.session_id)
        return None
    except JobRuntimeExceeded:
        # The job deadline ends a card call as cards_call_failed does: retried, or the levels on the last attempt.
        if job.attempt_count < job.max_attempts:
            raise
        logger.warning("steps_cards_failed error_code=job_runtime_exceeded job_id=%s session_id=%s",
                       context.job_id, context.session_id)
        return None
    finally:
        _record_calls(context, transport, CARDS_EFFORT, rows)


def score_steps(job: JobRunModel, inputs: Any, score_run_id: str) -> tuple[ScoreResult, Interpretation, dict[str, Any] | None]:
    """The steps_v1 result and any feedback content. Study exits keep the content private."""
    from app.services.assessment_runs import _steps_prior_record, _session_feedback_condition
    from app.services.score_job_lifecycle import _persist_score_job_stage

    session: Session = inputs.session
    engine_sha = steps_engine_sha()
    resolved = resolve_session_binding(session.instrument_snapshot)
    label = session_version_label(session.instrument_snapshot)
    pins = unit_pins(resolved)
    if label in RECOVERY_DAY_PINS and pins != RECOVERY_DAY_PINS[label]():
        raise ValueError("steps_version_pins_mismatch")
    wording = steps_wording(
        unit_wording(session.instrument_snapshot),
        library_questions=resolved.library_questions, library_phrases=resolved.library_phrases,
    )
    missing = [step for step in step_tiers(resolved.rubric) if step not in wording.questions or step not in wording.phrases]
    if missing:
        raise ValueError(f"steps_wording_missing:{missing[0]}")
    records, task1 = steps_packet_inputs(tenant_id=job.tenant_id, session_id=str(session.id))
    from app.services.steps_checkpoint_binding import clip_event_records
    if records.task not in resolved.facts:
        raise ValueError("steps_binding_task_missing")
    # Read the Task 1 record before any model call, so a refusal spends nothing. It comes from
    # policy.source_session_id, and the packet's Task 1 from the attempt group: both name one session.
    if task1 is not None and str(session.policy.get("source_session_id")) != str(task1.trace.session_id):
        raise ValueError("steps_task1_session_mismatch")
    records, task1 = clip_event_records(records, task1, inputs.event_boundaries)
    prior: object = _steps_prior_record(session) if records.task == 2 else None
    if records.task == 2 and not isinstance(prior, StepsSessionRecord):
        raise ValueError("steps_prior_record_required")
    # L505 compares the step answers of the two records, so both need the same rubric.
    if isinstance(prior, StepsSessionRecord) and prior.pins.rubric_sha256 != resolved.rubric.sha256:
        raise ValueError("steps_task1_rubric_mismatch")
    dimensions = unit_dimensions(session.instrument_snapshot)
    # L760: a subset unit has no overall, so no Task 2 rise to report; the unit check refuses its Task 2.
    if records.task == 2 and dimensions != STEPS_DIMENSIONS:
        raise ValueError("steps_dimension_subset_task2")
    context = LLMCallContext(tenant_id=job.tenant_id, purpose="steps_judge", session_id=str(session.id), job_id=job.id,
                             score_run_id=score_run_id, scorer_version=engine_sha, rubric_version=label)
    from app.services.steps_judging import judge_steps
    order = tuple(dim for dim in session_dimension_order(str(session.id)) if dim in dimensions)
    scored, route = judge_steps(job=job, inputs=inputs, run_id=score_run_id, resolved=resolved, records=records,
                         task1=task1, prior=prior, pins=pins, engine_sha=engine_sha, wording=wording,
                         context=context, order=order)
    entry = session_entry(
        str(session.id), records.task, order_rule="hash", dimension_order=order,
        packet_sha256=hashlib.sha256(scored.packet.text.encode()).hexdigest(), cells=scored.cells,
        names=item_names(resolved.rubric), dimensions=order,
    )
    record = StepsSessionRecord(
        version_label=label, order_rule="hash", dimension_order=cast(list[StepsDimension], list(order)),
        packet_sha256=entry["packet_sha256"], entry_sha256=entry["entry_sha256"], dimensions=entry["dimensions"],
        pins=StepsPins.model_validate(
            {**pins, "engine_sha": engine_sha, "model_route": route, "reasoning_effort": JUDGE_EFFORT}),
    )
    dimension_scores, overall_score = steps_scores(record)
    result = ScoreResult(
        session_id=session.id, scoring_protocol="steps_v1", session_record=record,
        objective_metrics=inputs.projected.objective_metrics, dimension_scores=dimension_scores,
        overall_score=overall_score, confidence=STEPS_CONFIDENCE, needs_human_review=STEPS_NEEDS_HUMAN_REVIEW,
        scorer_version=engine_sha, rubric_version=label, task_family_version=inputs.task_family_version,
        model_id=record.pins.model_route, llm_traces=[],
    )
    kind = "four dimension levels" if len(order) == 4 else "levels of " + ", ".join(order)
    interpretation = Interpretation(summary=f"steps_v1 {label}: {kind} from binary steps.")
    condition = _session_feedback_condition(session)
    if session.policy.get("study_exit") or not write_feedback_cards(feedback_condition=condition, attempt_index=records.task):
        return result, interpretation, None
    _persist_score_job_stage(job, "summarizing")
    cards = _write_cards(
        scored, resolved, records, session.instrument_snapshot, context, job, wording,
        panel_study=session.policy.get("panel_study") is True,
    )
    content = steps_content(
        result, cards, task=records.task, prior=prior if isinstance(prior, StepsSessionRecord) else None,
        rubric=resolved.rubric, feedback_condition=condition, improvement_bonus=bool(session.policy.get("improvement_bonus", False)),
        task1_only=set(resolved.facts) == {1}, wording=wording,
    )
    return result, interpretation, content


def serve_steps_feedback(job: JobRunModel, session: Session, score: ScoreResult, content: dict[str, Any]) -> None:
    """Serve the content pinned to this attempt's run.

    The serve holds the session row lock, then locks the job row, the score finalize order. A void
    session, an attempt the worker reclaimed, or a run that is no longer current fails with
    score_attempt_superseded and serves nothing. A served instance of another run fails with
    steps_served_run_mismatch.
    """
    from app.services.assessment_runs import _session_feedback_condition

    run_id = str(score.score_run_id)

    def session_guard(row: Any, events: list[dict]) -> None:
        if row is None or row.status == "void":
            raise RuntimeError("score_attempt_superseded")
        if any(event["event_type"] == "feedback_instance_served" and event["payload"].get("score_run_id") != run_id
               for event in events):
            raise ValueError("steps_served_run_mismatch")

    def fence(db: Any) -> None:
        run = db.scalar(select(ScoreRunModel).where(ScoreRunModel.tenant_id == job.tenant_id, ScoreRunModel.id == run_id,
                                                    ScoreRunModel.session_id == str(session.id)))
        if run is not None:
            from app.services.steps_checkpoint_store import finalize
            finalize(db, job, run, completed=True)
        owner = db.scalar(select(JobRunModel).where(JobRunModel.tenant_id == job.tenant_id, JobRunModel.id == job.id)
                          .with_for_update())
        if (owner is None or owner.attempt_count != job.attempt_count or owner.status != "running"
                or run is None or not run.is_current or run.status != "completed" or run.job_id != job.id):
            raise RuntimeError("score_attempt_superseded")

    serve_feedback_instance(session_id=session.id, tenant_id=job.tenant_id, score=score,
                            feedback_condition=_session_feedback_condition(session), content=content,
                            session_guard=session_guard, fence=fence)


def resumed_steps_report(job: JobRunModel, session: Session, *, attempt_index: int) -> Report | None:
    """The persisted report of this job's current run, when an earlier attempt of the job wrote it.

    None means score afresh: no earlier attempt of this job finished a run, or it stopped before
    it served required feedback. Private cards run in a separate job. A run whose required feedback is
    still unserved after the session left "submitted" fails with steps_feedback_not_served.
    """
    from app.services.assessment_runs import _session_feedback_condition
    from app.services.score_run import get_current_score_run

    current = get_current_score_run(tenant_id=job.tenant_id, session_id=str(session.id))
    if current is None or current["job_id"] != job.id:
        return None
    report = scoring_repository.get_report(session.id)
    if (report is None or report.score_result.scoring_protocol != "steps_v1"
            or str(report.score_result.score_run_id) != current["id"]):
        raise RuntimeError("steps_persisted_score_unavailable")
    served = first_served_feedback(tenant_id=job.tenant_id, session_id=session.id)
    if served is not None and served[0]["score_run_id"] != current["id"]:
        raise ValueError("steps_served_run_mismatch")
    if served is None and feedback_required(
        feedback_condition=_session_feedback_condition(session), attempt_index=attempt_index,
        study_exit=session.policy.get("study_exit", False),
    ):
        if session.status == "submitted":
            return None
        raise RuntimeError("steps_feedback_not_served")
    return report
