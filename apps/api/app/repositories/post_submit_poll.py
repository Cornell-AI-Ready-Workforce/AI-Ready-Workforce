"""Body-free versions for the post-submit candidate reads."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta

from sqlalchemy import Numeric, String, and_, cast, func, literal, literal_column, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by

from app.db.router import get_session_for_tenant
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
)
from app.models.workspace import (
    CandidateWorkspaceMessageModel,
)
from app.models.events import (
    EventLogModel,
)
from app.models.jobs import (
    JobRunModel,
)
from app.models.entities import (
    FeedbackChatMessageModel,
    ReportModel,
    ScoreResultModel,
    ScoreRunModel,
)
from app.models.sessions import (
    SessionModel,
)


def _versions(model, key, *conditions, value=None):
    # Match #396's xmin + epoch scheme, with endpoint-specific input sets.
    row_version = value if value is not None else cast(literal_column(f"{model.__tablename__}.xmin"), String)
    return select(func.md5(func.string_agg(key + ":" + row_version,
        aggregate_order_by(literal(","), key)))).where(*conditions).scalar_subquery()


def post_submit_poll_version(session_id: str, *, tenant_id: str, candidate_id: str | None, endpoint: str,
                             pending_reply_cutoff: datetime | None = None) -> str | None:
    from app.core.assessment_runs_common import ASSESSMENT_JOURNEY_TTL_HOURS, _now

    session = SessionModel
    participant = AssessmentParticipantModel
    epoch = func.floor(cast(cast(func.pg_snapshot_xmax(func.pg_current_snapshot()), String), Numeric) / 4294967296)
    with get_session_for_tenant(tenant_id) as db:
        query = select(session.policy["source_session_id"].as_string(),
                       session.policy["assessment_participant_id"].as_string(),
                       session.policy["study_exit"].as_boolean()).where(
            session.tenant_id == tenant_id, session.id == session_id,
            session.status.in_(["submitted", "scored"]),
        )
        if candidate_id is not None:
            query = query.where(session.candidate_id == candidate_id)
        if endpoint == "debrief":
            query = query.where(select(ReportModel.session_id).where(
                ReportModel.tenant_id == tenant_id, ReportModel.session_id == session.id,
            ).exists())
        context = db.execute(query).one_or_none()
        # Active sessions need lazy finalization; unpublished debriefs return 409.
        if context is None:
            return None
        source_id, participant_id, study_exit = context
        # The study exit contains a live survey redirect. Always resolve it on reload.
        if study_exit and endpoint == "self-assessment":
            return None
        links = db.execute(select(participant.id, participant.run_id, participant.source_session_id,
                                  participant.launch_metadata["next_attempt_participant_id"].as_string(),
                                  participant.revoked_at).where(
            participant.organization_id == tenant_id,
            or_(participant.session_id == session_id, participant.id == participant_id),
        )).all()
        if any(row[4] is not None for row in links) or (endpoint != "scoring-job" and not links):
            return None
        session_ids = {session_id, *([source_id] if source_id else []), *(row[2] for row in links if row[2])}
        participant_ids = {row[0] for row in links} | {row[3] for row in links if row[3]}
        run_ids = {row[1] for row in links if row[1]}
        # Debrief GET updates viewed/updated timestamps on every body read.
        # Only the viewed boolean affects a response; hashing xmin here would
        # invalidate every successful debrief. Keep all response/access inputs.
        participant_version = cast(func.jsonb_build_array(
            participant.id, participant.run_id, participant.task_family_id, participant.is_preview,
            participant.session_id, participant.participant_label, participant.participant_email,
            participant.launch_metadata, participant.attempt_group_id, participant.attempt_index,
            participant.attempt_role, participant.source_session_id, participant.source_pack_variant,
            participant.feedback_condition, participant.score_job_id, participant.revoked_at, participant.launched_at,
            participant.debrief_viewed_at.is_not(None),
            participant.launched_at <= _now() - timedelta(hours=ASSESSMENT_JOURNEY_TTL_HOURS),
        ), String)
        versions = [
            _versions(session, session.id, session.tenant_id == tenant_id, session.id.in_(session_ids)),
            _versions(participant, participant.id, participant.organization_id == tenant_id,
                      or_(participant.session_id.in_(session_ids), participant.id.in_(participant_ids),
                          participant.source_session_id == session_id), value=participant_version),
            _versions(EventLogModel, EventLogModel.id,
                      EventLogModel.tenant_id == tenant_id, EventLogModel.session_id.in_(session_ids)),
        ]
        if endpoint == "feedback-chat":
            message = FeedbackChatMessageModel
            # A read settles a pending reply when its lease ends or its job fails, with no earlier write.
            overdue = and_(message.status == "pending", message.created_at < pending_reply_cutoff)
            versions.extend([
                _versions(message, message.id, message.tenant_id == tenant_id, message.session_id == session_id,
                          value=cast(literal_column("feedback_chat_messages.xmin"), String) + cast(overdue, String)),
                _versions(JobRunModel, JobRunModel.id, JobRunModel.tenant_id == tenant_id,
                          JobRunModel.target_id == session_id, JobRunModel.job_type == "feedback_chat_reply",
                          value=JobRunModel.status),
            ])
        if endpoint in {"debrief", "scoring-job", "feedback-chat"}:
            # Pending pages refresh on scoring-job validators, even after the
            # job completes but before report publication or a self-rating save.
            for model, key in ((ReportModel, ReportModel.session_id), (ScoreResultModel, ScoreResultModel.id),
                               (ScoreRunModel, ScoreRunModel.id)):
                versions.append(_versions(model, key, model.tenant_id == tenant_id, model.session_id.in_(session_ids)))
            versions.extend([
                # Reflection may use the participant's preferred scoring job
                # rather than the latest one returned by the scoring-job route.
                _versions(JobRunModel, JobRunModel.id, JobRunModel.tenant_id == tenant_id,
                          JobRunModel.target_type == "session", JobRunModel.target_id == session_id,
                          JobRunModel.job_type == "score"),
                _versions(AssessmentRunModel, AssessmentRunModel.id,
                          AssessmentRunModel.organization_id == tenant_id, AssessmentRunModel.id.in_(run_ids)),
            ])
        if endpoint in {"debrief", "feedback-chat"}:
            versions.append(_versions(CandidateWorkspaceMessageModel, CandidateWorkspaceMessageModel.message_id,
                CandidateWorkspaceMessageModel.tenant_id == tenant_id, CandidateWorkspaceMessageModel.session_id.in_(session_ids)))
        values = list(db.execute(select(epoch, *versions)).one())
        if endpoint == "debrief":
            # Completion settings live in the shared organization registry even
            # when the participant's operational rows use an isolated data plane.
            from app.repositories.org_study_completion import org_study_completion
            from app.core.config import get_settings

            values.extend(org_study_completion(tenant_id, run_id, db=db) for run_id in sorted(run_ids))
            settings = get_settings()
            values.extend([settings.study_entry_run_id, settings.study_completion_redirect_url, settings.study_completion_code])
    return hashlib.sha256(json.dumps(values, default=str).encode()).hexdigest()
