"""Write transfer-study exit cards after the score is available, without another judgment."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid5

from aiw_scoring.engine_api import (
    check_facts, checkpoint_digest, facts_overlay, prepare_session, restore_dimension,
)
from sqlalchemy import select, update

from app.db.router import get_session_for_tenant
from app.models.entities import ScoreRunModel
from app.models.jobs import JobRunModel
from app.models.judge_checkpoints import StepsJudgeCheckpointModel as Checkpoint
from app.models.sessions import SessionModel
from app.providers.llm_call_context import LLMCallContext
from app.repositories import feedback_content
from app.repositories.runtime import scoring_repository, session_repository
from app.services.job_defaults import JOB_MAX_ATTEMPTS
from app.services.steps_checkpoint_binding import check_protected, clip_event_records, evidence_digest
from app.services.steps_checkpoint_store import VERSION, clear

JOB_TYPE = "private_feedback"


def enqueue(db, session, run):
    """Move the text-free checkpoints to the new job in the score publication transaction."""
    if not (session.policy.get("study_exit") and session.policy.get("raw_content_opt_in")
            and session.raw_content_purged_at is None):
        return
    job_id = str(uuid5(NAMESPACE_URL, f"{JOB_TYPE}:{session.tenant_id}:{run.id}"))
    if db.scalar(select(JobRunModel.id).where(JobRunModel.tenant_id == session.tenant_id, JobRunModel.id == job_id)):
        return
    job = JobRunModel(
        id=job_id, tenant_id=session.tenant_id, created_by="private_feedback",
        job_type=JOB_TYPE, target_type="score_run", target_id=run.id,
        request_payload={"session_id": session.id}, status="pending", max_attempts=JOB_MAX_ATTEMPTS[JOB_TYPE],
    )
    db.add(job)
    db.flush()
    db.execute(update(Checkpoint).where(
        Checkpoint.tenant_id == session.tenant_id, Checkpoint.job_id == run.job_id,
        Checkpoint.session_id == session.id,
    ).values(job_id=job.id))


def discard(db, job, *_):
    clear(db, tenant_id=job.tenant_id, session_id=job.request_payload["session_id"], job_id=job.id)


def refuse_requeue(db, job):
    # The terminal failure transaction has already removed the writing inputs.
    from app.services.score_job_lifecycle import ScoringInputUnavailableError
    raise ScoringInputUnavailableError


def _lock(db, job):
    from app.services.jobs import _worker_still_owns_job

    sid = job.request_payload["session_id"]
    session = db.scalar(select(SessionModel).where(
        SessionModel.tenant_id == job.tenant_id, SessionModel.id == sid,
    ).with_for_update())
    if session is None or session.status != "scored" or not session.policy.get("study_exit"):
        raise ValueError("private_feedback_session_invalid")
    prior = session.policy["source_session_id"]
    db.scalar(select(SessionModel).where(SessionModel.tenant_id == job.tenant_id,
              SessionModel.id == prior).with_for_update())
    if not job.lease_owner or not _worker_still_owns_job(
        db, job_id=job.id, worker_id=job.lease_owner, claimed_attempt=job.attempt_count,
    ):
        raise RuntimeError("job_ownership_lost")
    owner = db.get(JobRunModel, job.id)
    if (owner.tenant_id != job.tenant_id or owner.job_type != JOB_TYPE or owner.target_type != "score_run"
            or owner.target_id != job.target_id or owner.request_payload.get("session_id") != sid):
        raise ValueError("private_feedback_job_invalid")
    run = db.scalar(select(ScoreRunModel).where(
        ScoreRunModel.tenant_id == job.tenant_id, ScoreRunModel.id == job.target_id,
        ScoreRunModel.session_id == sid, ScoreRunModel.status == "completed",
    ))
    if run is None or run.judge_checkpoint_provenance is None:
        raise ValueError("private_feedback_run_invalid")
    if (not session.policy.get("raw_content_opt_in") or session.raw_content_purged_at is not None
            or run.id in (session.feedback_instance_content or {})):
        return None
    return run.judge_checkpoint_provenance


def write(job: JobRunModel) -> dict:
    from app.services import steps_scoring as steps
    from app.services.assessment_runs import _steps_prior_record, _session_feedback_condition

    tenant = job.tenant_id
    sid = job.request_payload["session_id"]
    with get_session_for_tenant(tenant) as db:
        receipt = _lock(db, job)
        if receipt is None:
            return {"written": False}
        records, task1 = steps.steps_packet_inputs(tenant_id=tenant, session_id=sid, db=db)
        records, task1 = clip_event_records(records, task1, receipt["event_boundaries"])
        if records.task != 2 or evidence_digest(records, task1) != receipt["protected_sha256"]:
            raise ValueError("steps_checkpoint_input_changed")
        score = scoring_repository.get_score_for_run(UUID(sid), job.target_id, db=db)
        rows = db.scalars(select(Checkpoint).where(
            Checkpoint.tenant_id == tenant, Checkpoint.session_id == sid, Checkpoint.job_id == job.id,
        )).all()
        projections = {}
        for row in rows:
            if (row.payload_version != VERSION or row.binding_sha256 != receipt["binding_sha256"]
                    or checkpoint_digest(row.binding_manifest) != row.binding_sha256
                    or checkpoint_digest(row.payload) != row.payload_sha256
                    or row.source_score_run_id != receipt["dimensions"][row.dimension]["source_score_run_id"]):
                raise ValueError("steps_checkpoint_payload_damaged")
            projections[row.dimension] = row.payload
        if not score or not score.session_record or set(projections) != set(score.session_record.dimension_order):
            raise ValueError("steps_checkpoint_source_mismatch")
        manifest = rows[0].binding_manifest

    session = session_repository.get_session(UUID(sid))
    if session is None or session.tenant_id != tenant:
        raise ValueError("private_feedback_session_invalid")
    prior = _steps_prior_record(session)
    if not prior or checkpoint_digest(prior.model_dump(mode="json")) != manifest["prior_sha256"]:
        raise ValueError("steps_task1_session_mismatch")
    instrument = session.instrument_snapshot
    resolved = steps.resolve_session_binding(instrument)
    wording = steps.steps_wording(steps.unit_wording(instrument), library_questions=resolved.library_questions,
                                  library_phrases=resolved.library_phrases)
    rubric = resolved.rubric
    facts = check_facts(rubric, 2, resolved.facts[2], facts_overlay(rubric.binding))
    record = score.session_record
    order = tuple(record.dimension_order)
    prepared = prepare_session(records, rubric=rubric, effective=facts, dimension_order=order, task1=task1)
    if hashlib.sha256(prepared.packet.text.encode()).hexdigest() != record.packet_sha256:
        raise ValueError("steps_checkpoint_input_changed")
    if checkpoint_digest(instrument) != manifest["instrument_sha256"]:
        raise ValueError("steps_checkpoint_input_changed")
    cells = {d: restore_dimension(d, projections[d], rubric=rubric, prepared=prepared, facts=facts) for d in order}
    if any(cells[d]["level"] != record.dimensions[d].level for d in order):
        raise ValueError("steps_checkpoint_source_mismatch")
    context = LLMCallContext(tenant_id=tenant, purpose="steps_cards", session_id=sid, job_id=job.id,
                             score_run_id=job.target_id, scorer_version=score.scorer_version, rubric_version=score.rubric_version)
    scored = SimpleNamespace(packet=prepared.packet, cells=cells, facts=facts)
    cards = steps._write_cards(scored, resolved, records, instrument, context, job, wording)
    # Checks alone never spend a second job attempt. An exhausted call with no
    # finished writer still fails the private job without storing a report.
    if cards is None or cards.failure_code in {"cards_call_failed", "job_runtime_exceeded"}:
        raise RuntimeError("steps_cards_call_failed")
    content = steps.steps_content(
        score, cards, task=2, prior=prior, rubric=rubric, feedback_condition=_session_feedback_condition(session),
        improvement_bonus=bool(session.policy.get("improvement_bonus", False)), task1_only=False, wording=wording,
    )
    with get_session_for_tenant(tenant) as db:
        current = _lock(db, job)
        if current is None:
            return {"written": False}
        if current != receipt:
            raise ValueError("steps_checkpoint_input_changed")
        check_protected(db, tenant_id=tenant, session_id=sid, expected=receipt["protected_sha256"],
                        boundaries=receipt["event_boundaries"])
        written = feedback_content.retain_feedback_content(
            db, tenant_id=tenant, session_id=sid, instance_id=job.target_id, content=content,
        )
        db.commit()
    return {"written": written}
