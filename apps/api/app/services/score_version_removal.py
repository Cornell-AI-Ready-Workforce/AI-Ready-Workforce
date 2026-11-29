"""Remove only unserved lab history after an exact dry-run payload proof."""

import hashlib
import json

from sqlalchemy import and_, delete, exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.principal_context import PrincipalContext, get_current_principal
from app.db.base import Base
from app.db.router import get_session_for_tenant
from app.models.assessments import AssessmentParticipantModel
from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
from app.models.jobs import JobRunModel
from app.models.score_promotions import ScorePromotionModel
from app.models.sessions import SessionModel
from app.schemas.score_version_removal import ScoreVersionRemovalRequest, ScoreVersionRemovalResponse
from app.services.score_switch import _current, _fail, _saved
from app.services.score_version_import import _refuse
from app.services.score_version_audit import ScoreVersionAudit


def _check_proof(request: ScoreVersionRemovalRequest, dry_run: bool) -> None:
    if dry_run and "payload_sha256" in request.model_fields_set:
        raise _refuse(422, "score_switch_removal_payload_forbidden", "A dry run must not send payload_sha256.")
    if not dry_run and request.payload_sha256 is None:
        raise _refuse(422, "score_switch_removal_payload_required", "A real call must send payload_sha256.")


def _select_rows(db: Session, tenant_id: str, ids: list[str], dry_run: bool):
    query = select(SessionModel).where(SessionModel.tenant_id == tenant_id,
                                      SessionModel.id.in_(ids)).order_by(SessionModel.id)
    sessions = db.scalars(query if dry_run else query.with_for_update()).all()
    if len(sessions) != len(ids):
        _fail("score_switch_session_not_found")
    previews = db.scalar(select(AssessmentParticipantModel.id).where(
        AssessmentParticipantModel.organization_id == tenant_id,
        AssessmentParticipantModel.session_id.in_(ids),
        AssessmentParticipantModel.is_preview.is_(True)).limit(1))
    if any(row.is_preview for row in sessions) or previews is not None:
        _fail("score_switch_session_preview")
    if db.scalar(select(JobRunModel.id).where(JobRunModel.tenant_id == tenant_id,
        JobRunModel.job_type == "score", JobRunModel.target_id.in_(ids),
        JobRunModel.status.in_(("pending", "running", "retrying"))).limit(1)) is not None:
        _fail("score_switch_score_job_active")
    promotions = db.scalars(select(ScorePromotionModel).where(
        ScorePromotionModel.tenant_id == tenant_id, ScorePromotionModel.session_id.in_(ids))).all()
    by_session = {row.session_id: row for row in promotions}
    for session in sessions:
        saved = by_session.get(session.id)
        if saved is None:
            raise _refuse(409, "score_switch_saved_rows_missing", "score_switch_saved_rows_missing")
        current, _ = _current(db, tenant_id, session.id)
        if current.id != saved.promoted_run_id:
            _fail("score_switch_current_run_changed")
    protected = {run_id for row in promotions for run_id in (row.prior_run_id, row.promoted_run_id)}
    query_runs = select(ScoreRunModel).where(
        ScoreRunModel.tenant_id == tenant_id, ScoreRunModel.session_id.in_(ids),
        ScoreRunModel.mode == "lab_import", ScoreRunModel.is_current.is_(False),
        ScoreRunModel.id.not_in(protected)).order_by(ScoreRunModel.id)
    runs = db.scalars(query_runs if dry_run else query_runs.with_for_update()).all()
    query_results = select(ScoreResultModel).where(
        ScoreResultModel.tenant_id == tenant_id, ScoreResultModel.score_run_id.in_([row.id for row in runs])
    ).order_by(ScoreResultModel.id)
    results = db.scalars(query_results if dry_run else query_results.with_for_update()).all()
    return runs, results


def _dependent_rows(db: Session, tenant_id: str, runs, results) -> None:
    targets = {ScoreRunModel.__table__: [row.id for row in runs],
               ScoreResultModel.__table__: [row.id for row in results]}
    for table in Base.metadata.tables.values():
        for constraint in table.foreign_key_constraints:
            target = constraint.referred_table
            ids = targets.get(target)
            if not ids:
                continue
            # These children are part of this same removal payload.
            if table is ScoreResultModel.__table__ and target is ScoreRunModel.__table__:
                continue
            join = and_(*(element.parent == element.column for element in constraint.elements))
            dependency = select(exists().select_from(table.join(target, join)).where(
                target.c.tenant_id == tenant_id, target.c.id.in_(ids)))
            if db.scalar(dependency):
                _fail("score_switch_removal_dependent_row")
    # The report pointer is intentionally not a database foreign key.
    if results and db.scalar(select(ReportModel.session_id).where(
        ReportModel.tenant_id == tenant_id,
        ReportModel.score_result_id.in_([row.id for row in results])).limit(1)) is not None:
        _fail("score_switch_removal_dependent_row")


def _canonical_payload(runs, results) -> tuple[str, str]:
    rows = {"score_runs": [_saved(row) for row in runs], "score_results": [_saved(row) for row in results]}
    try:
        payload = json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    except (TypeError, ValueError, UnicodeError):
        _fail("score_switch_removal_payload_invalid")
    return payload, digest


def remove_score_versions(request: ScoreVersionRemovalRequest, *, dry_run: bool,
                          audit: ScoreVersionAudit) -> ScoreVersionRemovalResponse:
    principal = get_current_principal()
    if not isinstance(principal, PrincipalContext) or principal.actor_type != "staff":
        raise _refuse(403, "score_switch_principal_required", "A delegated staff principal is required.")
    _check_proof(request, dry_run)
    ids = sorted(str(value) for value in request.session_ids)
    if len(ids) != len(set(ids)):
        raise _refuse(422, "score_switch_session_duplicate", "A session appears more than once.")
    tenant_id = principal.tenant_id
    with get_session_for_tenant(tenant_id) as db:
        if dry_run:
            db.connection(execution_options={"isolation_level": "REPEATABLE READ", "postgresql_readonly": True})
        runs, results = _select_rows(db, tenant_id, ids, dry_run)
        payload, digest = _canonical_payload(runs, results)
        if not dry_run and digest != request.payload_sha256:
            _fail("score_switch_removal_payload_mismatch")
        _dependent_rows(db, tenant_id, runs, results)
        count = len(runs) + len(results)
        response = ScoreVersionRemovalResponse(dry_run=dry_run, count=count, session_ids=request.session_ids,
                                               payload=payload, payload_sha256=digest)
        if dry_run or count == 0:
            return response
        try:
            db.execute(delete(ScoreResultModel).where(ScoreResultModel.tenant_id == tenant_id,
                                                     ScoreResultModel.id.in_([row.id for row in results])))
            db.execute(delete(ScoreRunModel).where(ScoreRunModel.tenant_id == tenant_id,
                                                  ScoreRunModel.id.in_([row.id for row in runs])))
            db.commit()
            audit.action = f"operator_score_version_remove:runs:{len(runs)}:results:{len(results)}"
        except IntegrityError as exc:
            db.rollback()
            if getattr(exc.orig, "sqlstate", None) == "23503":
                _fail("score_switch_removal_dependent_row")
            raise
    return response
