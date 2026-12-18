"""Switch serving rows without completing a score attempt or changing a session."""

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Never
from uuid import UUID

from sqlalchemy import inspect, select, update
from sqlalchemy.orm import Session as DBSession

from app.core.principal_context import PrincipalContext, get_current_principal
from app.db.router import get_session_for_tenant
from app.models.assessments import AssessmentParticipantModel
from app.models.entities import EmployerSessionViewModel, ReportModel, ScoreResultModel, ScoreRunModel
from app.models.jobs import JobRunModel
from app.models.score_promotions import ScorePromotionModel
from app.models.sessions import SessionModel
from app.projections import PROJECTION_VERSION, employer_session_view, load_stream_slice, report_summary
from app.repositories.score_run_results import result_belongs_to_run
from app.repositories.store import store
from app.schemas.contracts import Interpretation, ScoreResult
from app.schemas.score_switch import ScoreSwitchPromote, ScoreSwitchResponse, ScoreSwitchReverse
from app.schemas.sessions import Session
from app.services.score_version_import import STUDY1_SERVED_PROTOCOL, VERSION_PINS, _refuse, _scenario_code
from app.services.participant_identity import participant_identity_for_session
from app.services.score_version_audit import ScoreVersionAudit


def _fail(code: str) -> Never:
    raise _refuse(409, code, code)


def _saved(row: Any) -> dict[str, Any]:
    values = {}
    for column in inspect(type(row)).column_attrs:
        value = getattr(row, column.key)
        values[column.key] = value.isoformat() if isinstance(value, datetime) else deepcopy(value)
    return values


def _restore(db: DBSession, model: Any, saved: dict[str, Any]) -> None:
    values = dict(saved)
    for key in ("created_at", "updated_at"):
        if key in values:
            values[key] = datetime.fromisoformat(values[key])
    restored = db.execute(update(model).where(
        model.session_id == saved["session_id"], model.tenant_id == saved["tenant_id"],
    ).values(**values).returning(model.session_id))
    if restored.scalar_one_or_none() is None:
        db.add(model(**values))


def _current(db: DBSession, tenant_id: str, session_id: str) -> tuple[ScoreRunModel, ScoreResultModel]:
    rows = db.execute(select(ScoreRunModel, ScoreResultModel).join(ScoreResultModel,
        result_belongs_to_run()).where(
            ScoreRunModel.tenant_id == tenant_id, ScoreRunModel.session_id == session_id,
            ScoreRunModel.is_current.is_(True), ScoreRunModel.status == "completed")).all()
    if len(rows) != 1:
        _fail("score_switch_current_run_invalid")
    return rows[0][0], rows[0][1]


def _prepare(db: DBSession, session: SessionModel, request: ScoreSwitchPromote):
    tenant_id, session_id = session.tenant_id, session.id
    participants = db.scalars(select(AssessmentParticipantModel).where(
        AssessmentParticipantModel.organization_id == tenant_id,
        AssessmentParticipantModel.session_id == session_id)).all()
    if session.is_preview or any(row.is_preview for row in participants):
        _fail("score_switch_session_preview")
    if session.task_family_id not in request.family_ids:
        _fail("score_switch_family_not_allowed")
    code = _scenario_code(session.instrument_snapshot)
    if code:
        _fail(code)
    if not participants:
        _fail("score_switch_participant_missing")
    if db.get(ScorePromotionModel, session_id) is not None:
        _fail("score_switch_already_promoted")
    old_run, old_result = _current(db, tenant_id, session_id)
    if old_result.scoring_protocol != STUDY1_SERVED_PROTOCOL:
        _fail("score_switch_prior_protocol_invalid")
    versions = db.execute(select(ScoreRunModel, ScoreResultModel).join(ScoreResultModel,
        result_belongs_to_run()).where(
            ScoreRunModel.tenant_id == tenant_id, ScoreRunModel.session_id == session_id,
            ScoreRunModel.mode == "lab_import", ScoreRunModel.status == "completed",
            ScoreResultModel.rubric_version == request.version_label,
            ScoreResultModel.scoring_protocol == "steps_v1")).all()
    if len(versions) != 1:
        _fail("score_switch_version_count_invalid")
    version, result = versions[0]
    if not isinstance(result.session_record, dict) or result.session_record.get("version_label") != request.version_label:
        _fail("score_switch_version_label_mismatch")
    deployed = VERSION_PINS[request.version_label]()
    if any(result.session_record.get("pins", {}).get(key) != value for key, value in deployed.items()):
        _fail("score_switch_version_pins_mismatch")
    report = db.get(ReportModel, session_id)
    if report is None or report.tenant_id != tenant_id or report.score_result_id != old_result.id:
        _fail("score_switch_report_mismatch")
    view = db.get(EmployerSessionViewModel, session_id)
    score_payload = store.scores._serialize_row(result)
    original = report.payload["score_result"]
    score_payload.update(
        objective_metrics=deepcopy(old_result.objective_metrics),
        scored_at=old_result.scored_at,
        ai_collaboration_timeline=deepcopy(original.get("ai_collaboration_timeline", [])),
        tool_version_at_decision=original.get("tool_version_at_decision"),
        notice_delivered_at=original.get("notice_delivered_at"),
        session_record={**result.session_record, "lab_run_id": None},
    )
    score = ScoreResult.model_validate(score_payload)
    stream = load_stream_slice(UUID(session_id), tenant_id=tenant_id)
    typed_session = Session.model_validate(store.sessions._serialize_row(session))
    new_report = report_summary(stream, session=typed_session, score_result=score, interpretation=Interpretation(
        summary=f"steps_v1 {request.version_label}: four dimension levels from binary steps."))
    new_view = employer_session_view(stream, session=typed_session, score_result=score,
        review_status="awaiting_review", participant=participant_identity_for_session(
            typed_session).as_projection_participant()).model_dump(mode="json")
    if view is not None:
        # Identity, case and review fields belong to the existing view.
        fields = ("report_available", "score", "needs_human_review", "trigger_count", "last_scored_at")
        new_view = {**view.payload, **{key: new_view[key] for key in fields}}
    return old_run, version, report, view, new_report.model_dump(mode="json"), new_view


def _prepare_reverse(db: DBSession, session: SessionModel):
    tenant_id, session_id = session.tenant_id, session.id
    saved = db.get(ScorePromotionModel, session_id)
    if saved is None or saved.tenant_id != tenant_id:
        _fail("score_switch_saved_rows_missing")
    current, result = _current(db, tenant_id, session_id)
    if current.id != saved.promoted_run_id:
        _fail("score_switch_current_run_changed")
    report = db.get(ReportModel, session_id)
    if report is None or report.tenant_id != tenant_id or report.score_result_id != result.id:
        _fail("score_switch_report_mismatch")

    # The foreign key on prior_run_id checks the tenant but allows a different session.
    rows = db.execute(select(ScoreRunModel, ScoreResultModel.id).join(
        ScoreResultModel, result_belongs_to_run(),
    ).where(
        ScoreRunModel.tenant_id == tenant_id, ScoreRunModel.session_id == session_id,
        ScoreRunModel.id == saved.prior_run_id, ScoreRunModel.is_current.is_(False),
        ScoreRunModel.status == "completed",
    )).all()
    if len(rows) != 1:
        _fail("score_switch_prior_result_missing")
    prior, result_id = rows[0]
    # The restore uses these saved row keys as its update targets.
    snapshots = [saved.saved_report]
    if saved.saved_view is not None:
        snapshots.append(saved.saved_view)
    for row in snapshots:
        if not isinstance(row, dict) or row.get("tenant_id") != tenant_id or row.get("session_id") != session_id:
            _fail("score_switch_saved_rows_missing")
    payload = saved.saved_report.get("payload")
    score = payload.get("score_result") if isinstance(payload, dict) else None
    if (saved.saved_report.get("score_result_id") != result_id or not isinstance(score, dict)
            or score.get("id") != result_id):
        _fail("score_switch_report_mismatch")
    return saved, current, prior


def switch_scores(request: ScoreSwitchReverse, *, dry_run: bool, audit: ScoreVersionAudit) -> ScoreSwitchResponse:
    principal = get_current_principal()
    if not isinstance(principal, PrincipalContext) or principal.actor_type != "staff":
        raise _refuse(403, "score_switch_principal_required", "A delegated staff principal is required.")
    tenant_id = principal.tenant_id
    ids = sorted(str(value) for value in request.session_ids)
    if len(ids) != len(set(ids)):
        raise _refuse(422, "score_switch_session_duplicate", "A session appears more than once.")
    promote = isinstance(request, ScoreSwitchPromote)
    if isinstance(request, ScoreSwitchPromote) and request.version_label != "recovery_day_v3":
        raise _refuse(422, "score_version_label_unknown", "Unknown score version label.")
    with get_session_for_tenant(tenant_id) as db:
        query = select(SessionModel).where(SessionModel.tenant_id == tenant_id,
            SessionModel.id.in_(ids)).order_by(SessionModel.id)
        sessions = db.scalars(query if dry_run else query.with_for_update()).all()
        if len(sessions) != len(ids):
            _fail("score_switch_session_not_found")
        if db.scalar(select(JobRunModel.id).where(JobRunModel.tenant_id == tenant_id,
            JobRunModel.job_type == "score", JobRunModel.target_id.in_(ids),
            JobRunModel.status.in_(("pending", "running", "retrying"))).limit(1)) is not None:
            _fail("score_switch_score_job_active")
        prepared = []
        for session in sessions:
            if isinstance(request, ScoreSwitchPromote):
                prepared.append(_prepare(db, session, request))
            else:
                prepared.append(_prepare_reverse(db, session))
        response = ScoreSwitchResponse(dry_run=dry_run, count=len(ids), session_ids=request.session_ids)
        if dry_run:
            return response
        for item in prepared:
            if promote:
                old_run, version, report, view, new_report, new_view = item
                db.add(ScorePromotionModel(session_id=old_run.session_id, tenant_id=tenant_id,
                    prior_run_id=old_run.id, promoted_run_id=version.id, saved_report=_saved(report),
                    saved_view=_saved(view) if view is not None else None,
                    created_at=datetime.now(timezone.utc)))
                old_run.is_current = False
                db.flush()
                version.is_current = True
                report.payload = new_report
                if view is None:
                    db.add(EmployerSessionViewModel(session_id=old_run.session_id, tenant_id=tenant_id,
                        payload=new_view, projection_version=PROJECTION_VERSION,
                        stream_position=report.stream_position, created_at=report.created_at, updated_at=report.updated_at))
                else:
                    view.payload = new_view
            else:
                saved, current, prior = item
                current.is_current = False
                db.flush()
                prior.is_current = True
                _restore(db, ReportModel, saved.saved_report)
                if saved.saved_view is None:
                    view = db.get(EmployerSessionViewModel, saved.session_id)
                    if view is not None:
                        db.delete(view)
                else:
                    _restore(db, EmployerSessionViewModel, saved.saved_view)
                db.delete(saved)
            db.flush()
        label = request.version_label if isinstance(request, ScoreSwitchPromote) else "prior"
        action = f"operator_score_version_{'promote' if promote else 'reverse'}:{label}:{len(ids)}"
        db.commit()
        audit.action = action
    return response
