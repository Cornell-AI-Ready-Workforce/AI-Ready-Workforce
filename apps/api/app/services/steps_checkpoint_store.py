"""Fenced per-dimension checkpoints. Session locks always precede job locks.

A session checkpoints each dimension it scores: the 4, or its unit's subset (L760, unit_dimensions).
"""

import json
import logging
from typing import Any, Callable

from aiw_scoring.engine_api import checkpoint_digest
from sqlalchemy import delete, func, select

from app.db.router import get_session_for_tenant
from app.models.entities import ScoreRunModel
from app.models.events import EventLogModel
from app.models.jobs import JobRunModel
from app.models.judge_checkpoints import StepsJudgeCheckpointModel as Checkpoint
from app.models.sessions import SessionModel
from app.services.steps_binding import unit_dimensions
from app.services.steps_checkpoint_binding import EVENT_BOUNDARY_VERSION, check_protected, validate_event_boundaries

VERSION = 1
logger = logging.getLogger(__name__)


def _lock_job(db: Any, job: JobRunModel, *, completed: bool = False) -> Any:
    from app.services.jobs import _worker_still_owns_job

    session = db.scalar(select(SessionModel).where(SessionModel.tenant_id == job.tenant_id,
                        SessionModel.id == job.target_id).with_for_update())
    if (session is None or session.status not in {"submitted", "scored"}
            or (not completed and session.raw_content_purged_at is not None)):
        raise RuntimeError("score_attempt_superseded")
    if session.status == "scored" and db.scalar(select(ScoreRunModel.id).where(
        ScoreRunModel.tenant_id == job.tenant_id, ScoreRunModel.session_id == session.id,
        ScoreRunModel.is_current.is_(True), ScoreRunModel.status == "completed", ScoreRunModel.job_id == job.id,
    )) is None:
        raise RuntimeError("score_attempt_superseded")
    prior = (session.policy or {}).get("source_session_id")
    if prior:
        db.scalar(select(SessionModel).where(SessionModel.tenant_id == job.tenant_id,
                  SessionModel.id == prior).with_for_update())
    if not job.lease_owner or not _worker_still_owns_job(
        db, job_id=job.id, worker_id=job.lease_owner, claimed_attempt=job.attempt_count,
    ):
        raise RuntimeError("score_attempt_superseded")
    owner = db.get(JobRunModel, job.id)
    if (owner.tenant_id != job.tenant_id or owner.job_type != "score" or owner.target_type != "session"
            or owner.target_id != session.id or owner.request_payload.get("session_id") != session.id):
        raise RuntimeError("score_attempt_superseded")
    return session


def _lock(db: Any, job: JobRunModel, run_id: str, *, completed: bool = False) -> tuple[Any, Any]:
    session = _lock_job(db, job, completed=completed)
    run = db.scalar(select(ScoreRunModel).where(ScoreRunModel.tenant_id == job.tenant_id,
                    ScoreRunModel.id == run_id, ScoreRunModel.session_id == session.id,
                    ScoreRunModel.job_id == job.id))
    if (run is None or run.status != ("completed" if completed else "running")
            or (completed and (not run.is_current or run.job_attempt is None or run.job_attempt > job.attempt_count))
            or (not completed and run.job_attempt != job.attempt_count)):
        raise RuntimeError("score_attempt_superseded")
    return session, run


def _original_events(db: Any, job: JobRunModel, session: Any) -> dict | None:
    history = db.execute(select(ScoreRunModel, ScoreRunModel.judge_checkpoint_provenance.is_(None)).where(
        ScoreRunModel.tenant_id == job.tenant_id,
        ScoreRunModel.job_id == job.id)
        .order_by(ScoreRunModel.job_attempt.asc().nulls_first(), ScoreRunModel.created_at, ScoreRunModel.id)).all()
    ids = {session.id} | ({session.policy["source_session_id"]} if session.policy.get("source_session_id") else set())
    anchor = None
    for run, sql_null in history:
        if run.session_id != session.id:
            raise RuntimeError("steps_checkpoint_event_boundary_invalid")
        # Only a SQL-NULL prefix predates the column. JSON null is present, damaged metadata.
        if sql_null:
            if anchor is not None:
                raise RuntimeError("steps_checkpoint_original_boundary_missing")
            continue
        if run.judge_checkpoint_provenance is None:
            raise RuntimeError("steps_checkpoint_event_boundary_invalid")
        boundaries = validate_event_boundaries(run.judge_checkpoint_provenance, ids)
        if anchor is not None and boundaries != anchor:
            raise RuntimeError("steps_checkpoint_event_boundary_mismatch")
        anchor = boundaries
    if anchor is None and db.scalar(select(Checkpoint.job_id).where(
        Checkpoint.tenant_id == job.tenant_id, Checkpoint.job_id == job.id).limit(1)) is not None:
        raise RuntimeError("steps_checkpoint_original_boundary_missing")
    return anchor


def _run_event_boundaries(session: Any, receipt: Any, manifest: Any = None) -> dict:
    ids = {session.id} | ({session.policy["source_session_id"]} if session.policy.get("source_session_id") else set())
    boundaries = validate_event_boundaries(receipt, ids)
    if manifest is not None and validate_event_boundaries(manifest, ids) != boundaries:
        raise RuntimeError("steps_checkpoint_event_boundary_mismatch")
    return boundaries


def original_job_event_boundaries(job: JobRunModel) -> dict | None:
    with get_session_for_tenant(job.tenant_id) as db:
        session = _lock_job(db, job, completed=True)
        return _original_events(db, job, session)


def freeze_job_event_boundaries(db: Any, job: JobRunModel, events: list[dict]) -> dict:
    session = _lock_job(db, job)
    boundaries = _original_events(db, job, session)
    if boundaries is None:
        # The passed stream is the trusted initial setup snapshot, not request JSON.
        boundaries = {session.id: max((event["stream_position"] for event in events), default=0)}
        prior = session.policy.get("source_session_id")
        if prior:
            boundaries[prior] = db.scalar(select(func.max(EventLogModel.stream_position)).where(
                EventLogModel.tenant_id == job.tenant_id, EventLogModel.session_id == prior)) or 0
    return dict(event_boundary_version=EVENT_BOUNDARY_VERSION, event_boundaries=boundaries)


def _source(db: Any, row: Any, *, tenant_id: str, session_id: str, job_id: str) -> dict:
    source = db.scalar(select(ScoreRunModel).where(ScoreRunModel.tenant_id == tenant_id,
                       ScoreRunModel.id == row.source_score_run_id, ScoreRunModel.session_id == session_id,
                       ScoreRunModel.job_id == job_id, ScoreRunModel.job_attempt == row.source_job_attempt))
    if source is None:
        raise ValueError("steps_checkpoint_source_mismatch")
    return dict(source_score_run_id=row.source_score_run_id, source_job_attempt=row.source_job_attempt,
                binding_sha256=row.binding_sha256)


def _refuse(job: Any, dimension: str, code: str) -> None:
    logger.warning(json.dumps(dict(event="steps_checkpoint_refused", tenant_id=job.tenant_id,
                                  session_id=job.target_id, job_id=job.id, dimension=dimension, code=code)))


def load(job: JobRunModel, run_id: str, manifest: dict, protected: str,
         restore: Callable[[str, dict], dict]) -> dict[str, dict]:
    binding = checkpoint_digest(manifest)
    restored: dict[str, dict] = {}
    with get_session_for_tenant(job.tenant_id) as db:
        session, run = _lock(db, job, run_id)
        boundaries = _run_event_boundaries(session, run.judge_checkpoint_provenance, manifest)
        check_protected(db, tenant_id=job.tenant_id, session_id=session.id, expected=protected,
                        boundaries=boundaries)
        rows = db.scalars(select(Checkpoint).where(Checkpoint.tenant_id == job.tenant_id,
                          Checkpoint.job_id == job.id)).all()
        sources = {}
        for row in rows:
            try:
                if not isinstance(row.binding_manifest, dict):
                    raise ValueError("steps_checkpoint_binding_damaged")
                if row.binding_manifest.get("version") != manifest["version"]:
                    raise ValueError("steps_checkpoint_binding_version_mismatch")
                if (row.session_id != session.id or row.binding_sha256 != binding
                        or checkpoint_digest(row.binding_manifest) != binding):
                    raise ValueError("steps_checkpoint_binding_mismatch")
                if row.payload_version != VERSION:
                    raise ValueError("steps_checkpoint_version_mismatch")
                if checkpoint_digest(row.payload) != row.payload_sha256:
                    raise ValueError("steps_checkpoint_payload_damaged")
                cell = restore(row.dimension, row.payload)
                sources[row.dimension] = _source(db, row, tenant_id=job.tenant_id, session_id=session.id, job_id=job.id)
                restored[row.dimension] = cell
                logger.info(json.dumps(dict(event="steps_checkpoint_reused", tenant_id=job.tenant_id,
                    session_id=session.id, job_id=job.id, dimension=row.dimension, current_score_run_id=run_id,
                    source_score_run_id=row.source_score_run_id, source_job_attempt=row.source_job_attempt,
                    binding_sha256=binding)))
            except (ValueError, TypeError, KeyError) as exc:
                code = str(exc) if str(exc).startswith("steps_checkpoint_") else "steps_checkpoint_payload_invalid"
                _refuse(job, row.dimension, code)
                db.delete(row)
        run.judge_checkpoint_provenance = dict(**run.judge_checkpoint_provenance, binding_sha256=binding,
                                             protected_sha256=protected, dimensions=sources, skipped_dimensions=[])
        db.commit()
    return restored


def save(job: JobRunModel, run_id: str, manifest: dict, protected: str, dimension: str, payload: dict | None) -> None:
    binding = checkpoint_digest(manifest)
    with get_session_for_tenant(job.tenant_id) as db:
        session, run = _lock(db, job, run_id)
        boundaries = _run_event_boundaries(session, run.judge_checkpoint_provenance, manifest)
        check_protected(db, tenant_id=job.tenant_id, session_id=session.id, expected=protected,
                        boundaries=boundaries)
        row = db.get(Checkpoint, (job.tenant_id, job.id, dimension))
        receipt = dict(run.judge_checkpoint_provenance or {})
        if dimension not in unit_dimensions(session.instrument_snapshot):
            raise RuntimeError("steps_checkpoint_source_mismatch")
        if payload is None:
            if row is not None or dimension in receipt.get("dimensions", {}):
                raise RuntimeError("steps_checkpoint_write_conflict")
            receipt["skipped_dimensions"] = sorted({*receipt.get("skipped_dimensions", []), dimension})
        else:
            digest = checkpoint_digest(payload)
            if (dimension in receipt.get("skipped_dimensions", [])
                    or row is not None and (row.binding_sha256 != binding or row.payload_sha256 != digest)):
                raise RuntimeError("steps_checkpoint_write_conflict")
            if row is None:
                row = Checkpoint(tenant_id=job.tenant_id, job_id=job.id, session_id=session.id, dimension=dimension,
                                 source_score_run_id=run_id, source_job_attempt=job.attempt_count,
                                 payload_version=VERSION, binding_sha256=binding, binding_manifest=manifest, payload_sha256=digest, payload=payload)
                db.add(row)
            receipt["dimensions"] = {**receipt.get("dimensions", {}), dimension: _source(
                db, row, tenant_id=job.tenant_id, session_id=session.id, job_id=job.id)}
        run.judge_checkpoint_provenance = receipt
        db.commit()


def finalize(db: Any, job: JobRunModel, run: Any, *, completed: bool = False) -> None:
    receipt = run.judge_checkpoint_provenance
    if receipt is None:
        return
    session, _ = _lock(db, job, run.id, completed=completed)
    boundaries = _run_event_boundaries(session, receipt)
    check_protected(db, tenant_id=run.tenant_id, session_id=session.id, expected=receipt["protected_sha256"],
                    boundaries=boundaries)
    sources, skipped = receipt.get("dimensions"), receipt.get("skipped_dimensions")
    if (not isinstance(sources, dict) or not isinstance(skipped, list)
            or any(not isinstance(dim, str) for dim in skipped)
            or len(skipped) != len(set(skipped)) or set(sources) & set(skipped)
            or set(sources) | set(skipped) != unit_dimensions(session.instrument_snapshot)):
        raise RuntimeError("steps_checkpoint_source_mismatch")
    rows = db.scalars(select(Checkpoint).where(Checkpoint.tenant_id == run.tenant_id,
                      Checkpoint.job_id == run.job_id)).all()
    if any(row.binding_sha256 != receipt["binding_sha256"] for row in rows):
        raise RuntimeError("steps_checkpoint_source_mismatch")
    for row in rows:
        _run_event_boundaries(session, receipt, row.binding_manifest)
    actual = {row.dimension: _source(db, row, tenant_id=run.tenant_id, session_id=session.id, job_id=run.job_id)
              for row in rows}
    if actual != sources:
        raise RuntimeError("steps_checkpoint_source_mismatch")


def finish_publication(db: Any, *, job: JobRunModel, run_id: str) -> None:
    from app.services.private_feedback import enqueue

    session, run = _lock(db, job, run_id, completed=True)
    enqueue(db, session, run)
    # Report finalization and serving already checked protected inputs. Recovery
    # finishes that same completed result, without re-publishing checkpoint data.
    clear(db, tenant_id=job.tenant_id, session_id=session.id, job_id=run.job_id)


def clear(db: Any, *, tenant_id: str, session_id: str, job_id: str | None = None) -> None:
    query = delete(Checkpoint).where(Checkpoint.tenant_id == tenant_id, Checkpoint.session_id == session_id)
    if job_id is not None:
        query = query.where(Checkpoint.job_id == job_id)
    db.execute(query)
