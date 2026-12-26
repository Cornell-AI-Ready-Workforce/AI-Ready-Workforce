from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from tempfile import TemporaryFile
from typing import Any, BinaryIO
from zipfile import ZIP_DEFLATED, ZipFile

from sqlalchemy import ARRAY, String, and_, any_, false, func, inspect as sqlalchemy_inspect, literal, or_, select, text, tuple_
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
from app.services.candidate_data_archive import (
    ArchiveWriter,
    archive_writer,
    organization_writer,
    write_archive_manifest,
    write_candidate_table,
)
from app.services.org_directory import list_organizations
from app.services.candidate_export_objects import candidate_object_storage_files
from app.services.candidate_export_shared_files import (
    candidate_analytics_files,
    candidate_identity_files,
)
from app.services.retired_score_exports import RetiredScoreRows, retired_completion_files
from app.services.platform_operator_tenants import is_local_dedicated_tenant
from app.repositories.tenant_config import get_tenant_config


logger = logging.getLogger("aiw.platform_operator_exports")

EXPORT_FORMAT_VERSION = "1.0.0"
# Rows that the export holds at once. A session row carries its whole scenario snapshot.
_ROW_BATCH = 200
_SESSION_BATCH = 10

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


def _select(model: Any, *criteria: Any) -> Any:
    return select(model).where(*criteria).order_by(*sqlalchemy_inspect(model).primary_key)


def _session_select(model: Any, *, tenant_id: str, session_ids: set[str]) -> Any:
    return _select(model, model.tenant_id == tenant_id, model.session_id == _any_id(session_ids))


def _columns(db: Session, statement: Any, *columns: Any) -> list[Any]:
    """The named columns of the rows that statement selects, without loading the rows."""
    return list(db.execute(statement.with_only_columns(*columns)).all())


def _primary_values(db: Session, model: Any, statement: Any) -> set[str]:
    rows = _columns(db, statement, *sqlalchemy_inspect(model).primary_key)
    return {str(value) for row in rows for value in row if value is not None}


@dataclass(frozen=True)
class TenantCandidateIds:
    """What the shared identity and analytics files need from one organization's section."""

    candidate_ids: set[str]
    live_completions: set[tuple[str, str, str]]


def write_tenant_candidate_data(tenant_id: str, write: ArchiveWriter) -> TenantCandidateIds:
    """Write the raw candidate-related rows of one tenant under its active RLS principal, one row batch at a time."""

    table_manifest: dict[str, dict[str, Any]] = {}
    with get_session_for_tenant(tenant_id) as db:
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        sessions = _select(SessionModel, SessionModel.tenant_id == tenant_id)
        candidate_by_session = dict(_columns(db, sessions, SessionModel.id, SessionModel.candidate_id))
        session_ids = set(candidate_by_session)
        candidate_ids = set(candidate_by_session.values())
        participants = _select(
            AssessmentParticipantModel,
            AssessmentParticipantModel.organization_id == tenant_id,
        )
        participant_rows = _columns(
            db, participants, AssessmentParticipantModel.id, AssessmentParticipantModel.run_id,
            AssessmentParticipantModel.score_job_id, AssessmentParticipantModel.launch_metadata,
        )
        participant_ids = {row.id for row in participant_rows}
        candidate_ids.update(
            candidate_id
            for row in participant_rows
            if isinstance(row.launch_metadata, dict)
            if isinstance(candidate_id := row.launch_metadata.get("candidate_id"), str)
            and candidate_id
        )
        run_ids = {row.run_id for row in participant_rows if row.run_id is not None}
        assessment_runs = _select(
            AssessmentRunModel,
            AssessmentRunModel.organization_id == tenant_id,
            AssessmentRunModel.id == _any_id(run_ids),
        )

        score_runs = _session_select(ScoreRunModel, tenant_id=tenant_id, session_ids=session_ids)
        score_run_rows = _columns(
            db, score_runs, ScoreRunModel.id, ScoreRunModel.session_id, ScoreRunModel.job_id, ScoreRunModel.mode,
            ScoreRunModel.is_current, ScoreRunModel.status,
        )
        score_run_ids = {row.id for row in score_run_rows}
        score_results = _session_select(ScoreResultModel, tenant_id=tenant_id, session_ids=session_ids)
        score_result_rows = _columns(
            db, score_results, ScoreResultModel.id, ScoreResultModel.session_id, ScoreResultModel.score_run_id,
            ScoreResultModel.scoring_protocol, ScoreResultModel.scorer_version, ScoreResultModel.rubric_version,
        )
        llm_calls = _select(
            LLMCallRecordModel,
            LLMCallRecordModel.tenant_id == tenant_id,
            or_(LLMCallRecordModel.session_id == _any_id(session_ids),
                LLMCallRecordModel.score_run_id == _any_id(score_run_ids)),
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
            model: _session_select(model, tenant_id=tenant_id, session_ids=session_ids)
            for model in session_models
        }
        # Outside session_models: chat ids must not join related_ids, which selects the memory and audit rows.
        chat_messages = _session_select(FeedbackChatMessageModel, tenant_id=tenant_id, session_ids=session_ids)
        events = _session_select(EventLogModel, tenant_id=tenant_id, session_ids=session_ids)
        redteam_runs = _select(
            RedTeamRunModel,
            RedTeamRunModel.tenant_id == tenant_id,
            RedTeamRunModel.target_type == "session",
            RedTeamRunModel.target_id == _any_id(session_ids),
        )
        fairness_runs = _select(
            FairnessSmokeRunModel,
            FairnessSmokeRunModel.tenant_id == tenant_id,
            FairnessSmokeRunModel.target_session_id == _any_id(session_ids),
        )

        deliveries = _select(
            EmailDeliveryModel,
            EmailDeliveryModel.tenant_id == tenant_id,
            EmailDeliveryModel.kind == "assessment_invite",
            EmailDeliveryModel.assessment_participant_id == _any_id(participant_ids),
        )
        delivery_rows = _columns(db, deliveries, EmailDeliveryModel.id, EmailDeliveryModel.job_id)
        delivery_ids = {row.id for row in delivery_rows}
        delivery_events = _select(
            EmailDeliveryEventModel,
            EmailDeliveryEventModel.tenant_id == tenant_id,
            EmailDeliveryEventModel.delivery_id == _any_id(delivery_ids),
        )

        cohort_ids = {row.cohort_id for row in _columns(
            db, session_tables[CalibrationScoreModel], CalibrationScoreModel.cohort_id)}
        calibration_cohorts = _select(
            CalibrationCohortModel,
            CalibrationCohortModel.tenant_id == tenant_id,
            CalibrationCohortModel.cohort_id == _any_id(cohort_ids),
        )

        referenced_job_ids = {
            value
            for value in (
                *(row.score_job_id for row in participant_rows),
                *(row.job_id for row in delivery_rows),
                *(row.job_id for row in score_run_rows),
                *(row.job_id for row in _columns(db, llm_calls, LLMCallRecordModel.job_id)),
                *(row.submitted_job_id for row in _columns(db, redteam_runs, RedTeamRunModel.submitted_job_id)),
                *(row.submitted_job_id for row in _columns(db, fairness_runs, FairnessSmokeRunModel.submitted_job_id)),
            )
            if value is not None
        }
        jobs = _select(
            JobRunModel,
            JobRunModel.tenant_id == tenant_id,
            or_(JobRunModel.id == _any_id(referenced_job_ids), *(
                and_(JobRunModel.target_type == target_type, JobRunModel.target_id == _any_id(target_ids))
                for target_type, target_ids in (
                    ("session", session_ids),
                    ("assessment_participant", participant_ids),
                    ("email_delivery", delivery_ids),
                )
            )),
        )
        job_rows = _columns(db, jobs, JobRunModel.id, JobRunModel.idempotency_scope, JobRunModel.idempotency_key)
        job_ids = {row.id for row in job_rows}
        job_attempts = _select(
            JobAttemptModel,
            JobAttemptModel.tenant_id == tenant_id,
            JobAttemptModel.job_id == _any_id(job_ids),
        )
        idempotency_pairs = {
            (row.idempotency_scope, row.idempotency_key)
            for row in job_rows
            if row.idempotency_scope is not None and row.idempotency_key is not None
        }
        idempotency_rows = _select(
            IdempotencyCacheModel, _idempotency_match(idempotency_pairs) if idempotency_pairs else false())

        related_ids = (
            session_ids
            | participant_ids
            | run_ids
            | delivery_ids
            | job_ids
            | candidate_ids
        )
        for model, statement in (
            (ScoreRunModel, score_runs),
            (ScoreResultModel, score_results),
            (LLMCallRecordModel, llm_calls),
            (EventLogModel, events),
            (RedTeamRunModel, redteam_runs),
            (FairnessSmokeRunModel, fairness_runs),
            (EmailDeliveryEventModel, delivery_events),
            (CalibrationCohortModel, calibration_cohorts),
            (JobAttemptModel, job_attempts),
            *session_tables.items(),
        ):
            related_ids.update(_primary_values(db, model, statement))

        traces = _columns(
            db, session_tables[ContextInjectionTraceModel],
            ContextInjectionTraceModel.memory_entry_ids, ContextInjectionTraceModel.chunk_ids,
        )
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
        memory_entries = _select(
            MemoryEntryModel,
            MemoryEntryModel.tenant_id == tenant_id,
            or_(
                and_(
                    MemoryEntryModel.source_entity_type.in_(
                        CANDIDATE_MEMORY_SOURCE_TYPES
                    ),
                    MemoryEntryModel.source_entity_id == _any_id(related_ids),
                ),
                MemoryEntryModel.id == _any_id(referenced_memory_ids),
            ),
        )
        memory_rows = _columns(
            db, memory_entries, MemoryEntryModel.id, MemoryEntryModel.source_entity_type,
            MemoryEntryModel.source_entity_id, MemoryEntryModel.metadata_json, MemoryEntryModel.updated_at,
        )
        memory_entry_ids = {row.id for row in memory_rows}
        memory_chunks = _select(
            MemoryChunkModel,
            MemoryChunkModel.tenant_id == tenant_id,
            or_(MemoryChunkModel.memory_entry_id == _any_id(memory_entry_ids),
                MemoryChunkModel.id == _any_id(referenced_chunk_ids)),
        )
        audit_ids = related_ids | memory_entry_ids | _primary_values(db, MemoryChunkModel, memory_chunks)
        audits = _select(
            AuditLogModel,
            AuditLogModel.tenant_id == tenant_id,
            AuditLogModel.resource_type.in_(CANDIDATE_AUDIT_RESOURCE_TYPES),
            AuditLogModel.resource_id == _any_id(audit_ids),
        )

        ordered_tables = [
            (SessionModel, sessions),
            (AssessmentParticipantModel, participants),
            (AssessmentRunModel, assessment_runs),
            (EventLogModel, events),
            (ScoreRunModel, score_runs),
            (ScoreResultModel, score_results),
            (LLMCallRecordModel, llm_calls),
            *session_tables.items(),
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
        retired = RetiredScoreRows(score_run_rows, score_result_rows, memory_rows, promotions)
        # The export reads every row, so plan each cursor for its total cost instead of its first rows.
        db.execute(text("SET LOCAL cursor_tuple_fraction = 1"))
        for model, statement in ordered_tables:
            batch_size = _SESSION_BATCH if model is SessionModel else _ROW_BATCH
            batches = db.scalars(statement.execution_options(yield_per=batch_size)).partitions()
            table_manifest[model.__tablename__] = write_candidate_table(write, model, batches, retired)
        export_run_ids = {row.run_id for row in _columns(db, session_tables[ExportRunModel], ExportRunModel.run_id)}

    # L539: the export objects of a retired score are left out and listed in the manifest.
    object_storage_files, retired_export_objects = retired.export_objects(
        candidate_object_storage_files(tenant_id, export_run_ids))
    for path, body in object_storage_files.items():
        write(path, [body])
    write("manifest.json", [json.dumps(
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
    ).encode("utf-8")])
    return TenantCandidateIds(
        candidate_ids={candidate_id for candidate_id in candidate_ids if candidate_id},
        live_completions={
            (cohort_id_for(tenant_id, candidate_by_session[row.session_id]), row.scorer_version, row.rubric_version)
            for row in score_result_rows if row.scoring_protocol == "steps_v1"
        },
    )


def read_tenant_candidate_data(tenant_id: str) -> dict[str, bytes]:
    """The section of one tenant as paths and bodies."""
    files: dict[str, bytes] = {}
    write_tenant_candidate_data(tenant_id, lambda path, chunks: files.update({path: b"".join(chunks)}))
    return files


def build_operator_candidate_data_export(
    *,
    operator: PlatformOperatorContext,
) -> BinaryIO:
    candidate_ids: set[str] = set()
    live_completions: set[tuple[str, str, str]] = set()
    analytics_cohort_ids: set[str] = set()
    try:
        archive_file = TemporaryFile(mode="w+b")
    except OSError as exc:
        logger.warning("operator candidate data export failed error_type=%s", type(exc).__name__)
        raise OperatorCandidateDataExportUnavailableError from exc
    try:
        organizations = list_organizations()
        with ZipFile(archive_file, mode="w", compression=ZIP_DEFLATED) as archive:
            write_archive_manifest(archive, organizations, format_version=EXPORT_FORMAT_VERSION)
            for index, organization in enumerate(organizations, start=1):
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
                    section = write_tenant_candidate_data(
                        organization.organization_id, organization_writer(archive, index, organization))
                candidate_ids.update(section.candidate_ids)
                live_completions.update(section.live_completions)
                analytics_cohort_ids.update(
                    cohort_id_for(organization.organization_id, candidate_id)
                    for candidate_id in section.candidate_ids
                )
            write = archive_writer(archive)
            for path, body in candidate_identity_files(candidate_ids).items():
                write(path, [body])
            for path, body in retired_completion_files(
                candidate_analytics_files(analytics_cohort_ids), live_completions
            ).items():
                write(path, [body])
        archive_file.seek(0)
        return archive_file
    except BaseException as exc:
        archive_file.close()
        if isinstance(exc, OperatorCandidateDataExportUnavailableError) or not isinstance(exc, Exception):
            raise
        logger.warning(
            "operator candidate data export failed error_type=%s",
            type(exc).__name__,
        )
        raise OperatorCandidateDataExportUnavailableError from exc
