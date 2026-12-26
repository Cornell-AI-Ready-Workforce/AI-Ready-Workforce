from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import ARRAY, String, and_, any_, func, inspect as sqlalchemy_inspect, literal, or_, select, tuple_
from sqlalchemy.orm import Session

from app.core.principal_context import (
    PlatformOperatorContext,
    PrincipalContext,
    with_principal,
)
from app.db.router import get_session_for_tenant
from app.models.entities import (
    AppealRequestModel,
    AssistantFeedbackModel,
    CalibrationAdjudicationModel,
    CalibrationCohortModel,
    CalibrationScoreModel,
    EmployerSessionViewModel,
    EvidencePacketModel,
    FairnessSmokeRunModel,
    FeedbackChatMessageModel,
    HumanReviewModel,
    InterpretationViewModel,
    RedTeamRunModel,
    ReportModel,
    ReviewQueueModel,
    ScoreResultModel,
    ScoreRunModel,
    SubmissionReviewModel,
)
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
)
from app.models.events import (
    AuditLogModel,
    EventLogModel,
)
from app.models.workspace import (
    CandidateWorkspaceArtifactModel,
    CandidateWorkspaceArtifactRevisionModel,
    CandidateWorkspaceChangeSetModel,
    CandidateWorkspaceContextItemModel,
    CandidateWorkspaceMessageModel,
    CandidateWorkspaceStagedOutputModel,
    CandidateWorkspaceToolInvocationModel,
)
from app.models.memory import (
    ContextInjectionTraceModel,
    MemoryChunkModel,
    MemoryEntryModel,
    SessionMemoryDigestModel,
)
from app.models.sessions import (
    DeliverableModel,
    OralResponseModel,
    SessionClassifiedActionModel,
    SessionSegmentModel,
    SessionModel,
    WorkspaceDictationRecordingModel,
)
from app.models.email import (
    EmailDeliveryEventModel,
    EmailDeliveryModel,
)
from app.models.retention import (
    ExportRunModel,
)
from app.models.jobs import (
    IdempotencyCacheModel,
    JobAttemptModel,
    JobRunModel,
)
from app.models.model_calls import (
    LLMCallRecordModel,
)
from app.db.analytics_outbox import cohort_id_for
from app.services.candidate_data_archive import build_candidate_archive, add_candidate_table as _add_table, row_primary_values as _row_primary_values
from app.services.org_directory import list_organizations
from app.services.candidate_export_objects import candidate_object_storage_files
from app.services.candidate_export_shared_files import (
    candidate_analytics_files,
    candidate_identity_files,
    candidate_ids_from_files,
)
from app.services.retired_score_exports import RetiredScoreRows, retired_completion_files
from app.services.platform_operator_tenants import is_local_dedicated_tenant
from app.repositories.tenant_config import get_tenant_config


logger = logging.getLogger("aiw.platform_operator_exports")

EXPORT_FORMAT_VERSION = "1.0.0"

CANDIDATE_AUDIT_RESOURCE_TYPES = frozenset(
    {
        "appeal_request",
        "assessment_participant",
        "assessment_participant_link",
        "assessment_run",
        "assessment_run_events",
        "calibration_adjudication",
        "evidence_packet",
        "event",
        "human_review",
        "redteam",
        "report",
        "report_interpret",
        "report_summary",
        "session",
        "session_export",
        "session_score",
        "submission_evidence",
        "submission_review",
    }
)
CANDIDATE_MEMORY_SOURCE_TYPES = frozenset(
    {"human_review", "interpretation_view", "session_digest"}
)


class OperatorCandidateDataExportUnavailableError(RuntimeError):
    """Raised when a complete cross-organization candidate export cannot be built."""


def _any_id(ids: set[str]) -> Any:
    # One array parameter: PostgreSQL accepts 65,535 parameters for each statement, and
    # these ids grow with the sessions, jobs and events of the tenant.
    return any_(literal(list(ids), ARRAY(String)))


def _idempotency_match(pairs: set[tuple[str, str]]) -> Any:
    # Two array parameters, for the same reason as _any_id. PostgreSQL unnests them in step.
    scopes, keys = zip(*pairs)
    return tuple_(IdempotencyCacheModel.scope, IdempotencyCacheModel.key).in_(select(
        func.unnest(literal(list(scopes), ARRAY(String))), func.unnest(literal(list(keys), ARRAY(String)))))


def _select_rows(db: Session, model: Any, *criteria: Any) -> list[Any]:
    statement: Any = select(model)
    if criteria:
        statement = statement.where(*criteria)
    primary_keys: Any = sqlalchemy_inspect(model).primary_key
    if primary_keys:
        statement = statement.order_by(*primary_keys)
    return list(db.execute(statement).scalars().all())


def _session_rows(
    db: Session,
    model: Any,
    *,
    tenant_id: str,
    session_ids: set[str],
) -> list[Any]:
    if not session_ids:
        return []
    return _select_rows(
        db,
        model,
        model.tenant_id == tenant_id,
        model.session_id == _any_id(session_ids),
    )





def read_tenant_candidate_data(tenant_id: str) -> dict[str, bytes]:
    """Return raw candidate-related rows for one tenant under its active RLS principal."""

    files: dict[str, bytes] = {}
    table_manifest: dict[str, dict[str, Any]] = {}
    with get_session_for_tenant(tenant_id) as db:
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        sessions = _select_rows(db, SessionModel, SessionModel.tenant_id == tenant_id)
        session_ids = {row.id for row in sessions}
        candidate_ids = {row.candidate_id for row in sessions}
        participants = _select_rows(
            db,
            AssessmentParticipantModel,
            AssessmentParticipantModel.organization_id == tenant_id,
        )
        participant_ids = {row.id for row in participants}
        candidate_ids.update(
            candidate_id
            for row in participants
            if isinstance(row.launch_metadata, dict)
            if isinstance(candidate_id := row.launch_metadata.get("candidate_id"), str)
            and candidate_id
        )
        run_ids = {row.run_id for row in participants if row.run_id is not None}
        assessment_runs = (
            _select_rows(
                db,
                AssessmentRunModel,
                AssessmentRunModel.organization_id == tenant_id,
                AssessmentRunModel.id == _any_id(run_ids),
            )
            if run_ids
            else []
        )

        score_runs = _session_rows(
            db,
            ScoreRunModel,
            tenant_id=tenant_id,
            session_ids=session_ids,
        )
        score_run_ids = {row.id for row in score_runs}
        score_results = _session_rows(
            db,
            ScoreResultModel,
            tenant_id=tenant_id,
            session_ids=session_ids,
        )
        llm_criteria = []
        if session_ids:
            llm_criteria.append(LLMCallRecordModel.session_id == _any_id(session_ids))
        if score_run_ids:
            llm_criteria.append(LLMCallRecordModel.score_run_id == _any_id(score_run_ids))
        llm_calls = (
            _select_rows(
                db,
                LLMCallRecordModel,
                LLMCallRecordModel.tenant_id == tenant_id,
                or_(*llm_criteria),
            )
            if llm_criteria
            else []
        )

        session_models = (
            SessionClassifiedActionModel,
            SessionSegmentModel,
            ReportModel,
            EmployerSessionViewModel,
            HumanReviewModel,
            AppealRequestModel,
            ExportRunModel,
            EvidencePacketModel,
            ReviewQueueModel,
            SubmissionReviewModel,
            CalibrationScoreModel,
            CalibrationAdjudicationModel,
            CandidateWorkspaceArtifactModel,
            CandidateWorkspaceArtifactRevisionModel,
            CandidateWorkspaceStagedOutputModel,
            CandidateWorkspaceChangeSetModel,
            CandidateWorkspaceContextItemModel,
            CandidateWorkspaceMessageModel,
            CandidateWorkspaceToolInvocationModel,
            AssistantFeedbackModel,
            InterpretationViewModel,
            ContextInjectionTraceModel,
            SessionMemoryDigestModel,
            DeliverableModel,
            OralResponseModel,
            WorkspaceDictationRecordingModel,
        )
        session_tables = {
            model: _session_rows(
                db,
                model,
                tenant_id=tenant_id,
                session_ids=session_ids,
            )
            for model in session_models
        }
        # Outside session_models: chat ids must not join related_ids, which selects the memory and audit rows.
        chat_messages = _session_rows(
            db,
            FeedbackChatMessageModel,
            tenant_id=tenant_id,
            session_ids=session_ids,
        )
        events = _session_rows(
            db,
            EventLogModel,
            tenant_id=tenant_id,
            session_ids=session_ids,
        )
        redteam_runs = (
            _select_rows(
                db,
                RedTeamRunModel,
                RedTeamRunModel.tenant_id == tenant_id,
                RedTeamRunModel.target_type == "session",
                RedTeamRunModel.target_id == _any_id(session_ids),
            )
            if session_ids
            else []
        )
        fairness_runs = (
            _select_rows(
                db,
                FairnessSmokeRunModel,
                FairnessSmokeRunModel.tenant_id == tenant_id,
                FairnessSmokeRunModel.target_session_id == _any_id(session_ids),
            )
            if session_ids
            else []
        )

        deliveries = (
            _select_rows(
                db,
                EmailDeliveryModel,
                EmailDeliveryModel.tenant_id == tenant_id,
                EmailDeliveryModel.kind == "assessment_invite",
                EmailDeliveryModel.assessment_participant_id == _any_id(participant_ids),
            )
            if participant_ids
            else []
        )
        delivery_ids = {row.id for row in deliveries}
        delivery_events = (
            _select_rows(
                db,
                EmailDeliveryEventModel,
                EmailDeliveryEventModel.tenant_id == tenant_id,
                EmailDeliveryEventModel.delivery_id == _any_id(delivery_ids),
            )
            if delivery_ids
            else []
        )

        calibration_scores = session_tables[CalibrationScoreModel]
        cohort_ids = {row.cohort_id for row in calibration_scores}
        calibration_cohorts = (
            _select_rows(
                db,
                CalibrationCohortModel,
                CalibrationCohortModel.tenant_id == tenant_id,
                CalibrationCohortModel.cohort_id == _any_id(cohort_ids),
            )
            if cohort_ids
            else []
        )

        referenced_job_ids = {
            value
            for value in (
                *(row.score_job_id for row in participants),
                *(row.job_id for row in deliveries),
                *(row.job_id for row in score_runs),
                *(row.job_id for row in llm_calls),
                *(row.submitted_job_id for row in redteam_runs),
                *(row.submitted_job_id for row in fairness_runs),
            )
            if value is not None
        }
        job_criteria = []
        if referenced_job_ids:
            job_criteria.append(JobRunModel.id == _any_id(referenced_job_ids))
        for target_type, target_ids in (
            ("session", session_ids),
            ("assessment_participant", participant_ids),
            ("email_delivery", delivery_ids),
        ):
            if target_ids:
                job_criteria.append(
                    and_(
                        JobRunModel.target_type == target_type,
                        JobRunModel.target_id == _any_id(target_ids),
                    )
                )
        jobs = (
            _select_rows(
                db,
                JobRunModel,
                JobRunModel.tenant_id == tenant_id,
                or_(*job_criteria),
            )
            if job_criteria
            else []
        )
        job_ids = {row.id for row in jobs}
        job_attempts = (
            _select_rows(
                db,
                JobAttemptModel,
                JobAttemptModel.tenant_id == tenant_id,
                JobAttemptModel.job_id == _any_id(job_ids),
            )
            if job_ids
            else []
        )
        idempotency_pairs = {
            (row.idempotency_scope, row.idempotency_key)
            for row in jobs
            if row.idempotency_scope is not None and row.idempotency_key is not None
        }
        idempotency_rows = (
            _select_rows(db, IdempotencyCacheModel, _idempotency_match(idempotency_pairs))
            if idempotency_pairs
            else []
        )

        related_ids = (
            session_ids
            | participant_ids
            | run_ids
            | delivery_ids
            | job_ids
            | candidate_ids
        )
        for rows in (
            score_runs,
            score_results,
            llm_calls,
            events,
            redteam_runs,
            fairness_runs,
            delivery_events,
            calibration_scores,
            calibration_cohorts,
            job_attempts,
            *session_tables.values(),
        ):
            related_ids.update(_row_primary_values(rows))

        traces = session_tables[ContextInjectionTraceModel]
        referenced_memory_ids = {
            str(memory_id)
            for trace in traces
            for memory_id in (trace.memory_entry_ids or [])
        }
        referenced_chunk_ids = {
            str(chunk_id)
            for trace in traces
            for chunk_id in (trace.chunk_ids or [])
        }
        memory_criteria = []
        if related_ids:
            memory_criteria.append(
                and_(
                    MemoryEntryModel.source_entity_type.in_(
                        CANDIDATE_MEMORY_SOURCE_TYPES
                    ),
                    MemoryEntryModel.source_entity_id == _any_id(related_ids),
                )
            )
        if referenced_memory_ids:
            memory_criteria.append(MemoryEntryModel.id == _any_id(referenced_memory_ids))
        memory_entries = (
            _select_rows(
                db,
                MemoryEntryModel,
                MemoryEntryModel.tenant_id == tenant_id,
                or_(*memory_criteria),
            )
            if memory_criteria
            else []
        )
        memory_entry_ids = {row.id for row in memory_entries}
        chunk_criteria = []
        if memory_entry_ids:
            chunk_criteria.append(MemoryChunkModel.memory_entry_id == _any_id(memory_entry_ids))
        if referenced_chunk_ids:
            chunk_criteria.append(MemoryChunkModel.id == _any_id(referenced_chunk_ids))
        memory_chunks = (
            _select_rows(
                db,
                MemoryChunkModel,
                MemoryChunkModel.tenant_id == tenant_id,
                or_(*chunk_criteria),
            )
            if chunk_criteria
            else []
        )
        related_ids.update(_row_primary_values(memory_entries))
        related_ids.update(_row_primary_values(memory_chunks))
        audits = (
            _select_rows(
                db,
                AuditLogModel,
                AuditLogModel.tenant_id == tenant_id,
                AuditLogModel.resource_type.in_(CANDIDATE_AUDIT_RESOURCE_TYPES),
                AuditLogModel.resource_id == _any_id(related_ids),
            )
            if related_ids
            else []
        )

        ordered_tables = [
            (SessionModel, sessions),
            (AssessmentParticipantModel, participants),
            (AssessmentRunModel, assessment_runs),
            (EventLogModel, events),
            (ScoreRunModel, score_runs),
            (ScoreResultModel, score_results),
            (LLMCallRecordModel, llm_calls),
            *[(model, session_tables[model]) for model in session_models],
            (FeedbackChatMessageModel, chat_messages),
            (RedTeamRunModel, redteam_runs),
            (FairnessSmokeRunModel, fairness_runs),
            (EmailDeliveryModel, deliveries),
            (EmailDeliveryEventModel, delivery_events),
            (CalibrationCohortModel, calibration_cohorts),
            (JobRunModel, jobs),
            (JobAttemptModel, job_attempts),
            (IdempotencyCacheModel, idempotency_rows),
            (MemoryEntryModel, memory_entries),
            (MemoryChunkModel, memory_chunks),
            (AuditLogModel, audits),
        ]
        from app.models.score_promotions import ScorePromotionModel

        promotions = list(db.scalars(select(ScorePromotionModel).where(ScorePromotionModel.tenant_id == tenant_id)))
        retired = RetiredScoreRows(score_runs, score_results, memory_entries, promotions)
        for model, rows in ordered_tables:
            _add_table(files, table_manifest, model, rows, retired)

    # L539: the export objects of a retired score are left out and listed in the manifest.
    object_storage_files, retired_export_objects = retired.export_objects(candidate_object_storage_files(
        tenant_id,
        {row.run_id for row in session_tables[ExportRunModel]},
    ))
    files.update(object_storage_files)
    files["manifest.json"] = json.dumps(
        {
            "candidate_ids": sorted(candidate_ids),
            "candidate_export_object_count": len(object_storage_files),
            "retired_export_objects": retired_export_objects,
            "session_artifact_count": 0,
            "tables": table_manifest,
            "tenant_id": tenant_id,
        },
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ).encode("utf-8")
    return files


def build_operator_candidate_data_export(
    *,
    operator: PlatformOperatorContext,
) -> bytes:
    tenant_archives: list[tuple[Any, dict[str, bytes]]] = []
    candidate_ids: set[str] = set()
    analytics_cohort_ids: set[str] = set()
    try:
        organizations = list_organizations()
        for organization in organizations:
            delegated = PrincipalContext(
                tenant_id=organization.organization_id,
                user_id=operator.subject,
                actor_type="staff",
            )
            with with_principal(delegated):
                if (
                    get_tenant_config(organization.organization_id).isolation_tier == "dedicated"
                    and not is_local_dedicated_tenant(organization.organization_id, organization.slug)
                ):
                    raise OperatorCandidateDataExportUnavailableError
                files = read_tenant_candidate_data(organization.organization_id)
            tenant_archives.append((organization, files))
            tenant_candidate_ids = candidate_ids_from_files(files)
            candidate_ids.update(tenant_candidate_ids)
            analytics_cohort_ids.update(
                cohort_id_for(organization.organization_id, candidate_id)
                for candidate_id in tenant_candidate_ids
            )
        identity_files = candidate_identity_files(candidate_ids)
        analytics_files = retired_completion_files(candidate_analytics_files(analytics_cohort_ids), tenant_archives)
    except OperatorCandidateDataExportUnavailableError:
        raise
    except Exception as exc:
        logger.warning(
            "operator candidate data export failed error_type=%s",
            type(exc).__name__,
        )
        raise OperatorCandidateDataExportUnavailableError from exc

    try:
        return build_candidate_archive(tenant_archives, identity_files, analytics_files,
                                       format_version=EXPORT_FORMAT_VERSION)
    except Exception as exc:
        logger.warning(
            "operator candidate data archive failed error_type=%s",
            type(exc).__name__,
        )
        raise OperatorCandidateDataExportUnavailableError from exc
