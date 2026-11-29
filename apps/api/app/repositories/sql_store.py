from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from datetime import datetime
from typing import Any, Callable

from sqlalchemy import Select, and_, or_, select, update
from sqlalchemy.orm import sessionmaker

from app.db.session import SessionLocal
from app.models.retention import (
    AdminPolicyModel,
    ExportRunModel,
)
from app.models.entities import (
    AnalyticsAICallSummaryModel,
    AnalyticsDeliveryEventModel,
    AnalyticsReviewOverrideModel,
    AnalyticsScoreCompletionModel,
    AnalyticsSessionSubmissionModel,
    AppealRequestModel,
    CalibrationAdjudicationModel,
    CalibrationCohortModel,
    CalibrationScoreModel,
    AssistantFeedbackModel,
    EmployerSessionViewModel,
    EvidencePacketModel,
    FairnessSmokeRunModel,
    HumanReviewModel,
    InterpretationViewModel,
    RedTeamRunModel,
    ReportModel,
    ReviewQueueModel,
    ScoreResultModel,
    ScoreRunModel,
    SubmissionReviewModel,
)
from app.models.instruments import (
    BusinessContextPackModel,
    CaseDatasetModel,
    CaseSpecModel,
    RubricModel,
    SourcePackModel,
    TaskFamilyModel,
    TaskQualitySignalModel,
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
    SessionModel,
    WorkspaceDictationRecordingModel,
)
from app.models.jobs import (
    JobAttemptModel,
    JobRunModel,
    ReleaseGateSnapshotModel,
    WorkerHeartbeatModel,
)
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
)
from app.models.model_calls import (
    LLMCallRecordModel,
)
from app.models.identity import (
    MembershipModel,
    OrgInviteModel,
    SSOStateModel,
    UserModel,
)
from app.models.organizations import (
    OrganizationModel,
    TenantConfigModel,
    TenantDatabaseRegistryModel,
)
from app.repositories.session_reads import lock_session
from app.repositories.score_run_results import score_result_for_run
from app.repositories.sql_store_domains.audit import SQLAuditLogList
from app.repositories.sql_store_domains.events import SQLEventMap
from app.repositories.sql_store_domains.idempotency import SQLIdempotencyCache
from app.repositories.sql_store_domains.maps import SQLPayloadMap, SQLRowMap
from app.repositories.sql_store_domains.values import _now, _to_storage_key
from app.repositories.sql_store_domains.identity import SQLIdentityMixin
from app.repositories.sql_store_domains.workspace_artifacts import SQLWorkspaceArtifactsMixin
from app.repositories.sql_store_domains.workspace_messages import SQLWorkspaceMessagesMixin
from app.repositories.sql_store_domains.workspace_context import SQLWorkspaceContextMixin
from app.repositories.sql_store_domains.workspace_tools import SQLWorkspaceToolsMixin
from app.repositories.sql_store_domains.workspace_shell import SQLWorkspaceShellMixin
from app.repositories.sql_store_domains.workspace_changesets import SQLWorkspaceChangesetsMixin
from app.repositories.sql_store_domains.workspace_revisions import SQLWorkspaceRevisionsMixin
from app.repositories.sql_store_domains.workspace_operations import SQLWorkspaceOperationsMixin
from app.repositories.sql_store_domains.workspace_staging import SQLWorkspaceStagingMixin


class ScoreServingIntegrityError(RuntimeError):
    """A session has score results but none map to a completed current run."""


class ScoreAttemptSupersededError(RuntimeError):
    """A score attempt tried to finalize after a newer attempt superseded it.

    Raised inside ``finalize_score_attempt`` when the target run is no longer
    ``running`` (a lease reclaim already terminalized it) or when its owning
    job has advanced to a later attempt. Fencing here stops a late
    expired-lease worker from resurrecting its run as ``completed``/current and
    overwriting the reclaimed worker's result (WS10 A3).
    """


def _routed_session_factory():
    """Return a session for the current tenant's operational data plane.

    Imported lazily to avoid a module cycle: the router consults the global
    store for tenant config and tenant-database registry rows.
    """
    from app.db.router import get_session_for_current_tenant

    return get_session_for_current_tenant()


class SQLStore(
    SQLIdentityMixin,
    SQLWorkspaceArtifactsMixin,
    SQLWorkspaceMessagesMixin,
    SQLWorkspaceContextMixin,
    SQLWorkspaceToolsMixin,
    SQLWorkspaceShellMixin,
    SQLWorkspaceChangesetsMixin,
    SQLWorkspaceRevisionsMixin,
    SQLWorkspaceOperationsMixin,
    SQLWorkspaceStagingMixin,
):
    def __init__(
        self,
        *,
        session_factory: sessionmaker = SessionLocal,
        tenant_session_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._session_factory = session_factory
        tenant_scoped = tenant_session_factory or (
            _routed_session_factory if session_factory is SessionLocal else session_factory
        )
        self._tenant_session_factory = tenant_scoped

        self.business_context_packs = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=BusinessContextPackModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.source_packs = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=SourcePackModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.organizations = SQLRowMap(
            session_factory=session_factory,
            model_cls=OrganizationModel,
            key_attr="id",
            uuid_keys=False,
        )
        self.users = SQLRowMap(
            session_factory=session_factory,
            model_cls=UserModel,
            key_attr="id",
            uuid_keys=False,
        )
        self.memberships = SQLRowMap(
            session_factory=session_factory,
            model_cls=MembershipModel,
            key_attr="id",
            uuid_keys=False,
        )
        self.org_invites = SQLRowMap(
            session_factory=session_factory,
            model_cls=OrgInviteModel,
            key_attr="id",
            uuid_keys=False,
        )
        self.cases = SQLRowMap(session_factory=tenant_scoped, model_cls=CaseSpecModel, key_attr="id", uuid_keys=True)
        self.task_families = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=TaskFamilyModel,
            key_attr="id",
            uuid_keys=True,
            tenant_parent=(CaseSpecModel, "case_id"),
        )
        self.rubrics = SQLRowMap(session_factory=tenant_scoped, model_cls=RubricModel, key_attr="id", uuid_keys=True)
        self.sessions = SQLRowMap(session_factory=tenant_scoped, model_cls=SessionModel, key_attr="id", uuid_keys=True)
        self.session_events = SQLEventMap(session_factory=tenant_scoped)
        # WS10 A3: score results are append-only across runs — a session may
        # carry more than one result row, so the map is keyed by the result's
        # own id (insert-per-attempt), not by session_id (which overwrote).
        # The serving result is resolved via ``current_score_result`` (the row
        # whose run is ``is_current=True``).
        self._scores_session_factory = tenant_scoped
        self.scores = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=ScoreResultModel,
            key_attr="id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.reports = SQLPayloadMap(
            session_factory=tenant_scoped,
            model_cls=ReportModel,
            key_attr="session_id",
            payload_attr="payload",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.employer_session_views = SQLPayloadMap(
            session_factory=tenant_scoped,
            model_cls=EmployerSessionViewModel,
            key_attr="session_id",
            payload_attr="payload",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.human_reviews = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=HumanReviewModel,
            key_attr="session_id",
            uuid_keys=True,
        )
        self.appeal_requests = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=AppealRequestModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.assessment_runs = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=AssessmentRunModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.assessment_participants = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=AssessmentParticipantModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.exports = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=ExportRunModel,
            key_attr="run_id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.evidence_packets = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=EvidencePacketModel,
            key_attr="packet_id",
            uuid_keys=True,
        )
        self.redteam_runs = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=RedTeamRunModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.release_gate_snapshots = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=ReleaseGateSnapshotModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.review_queue = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=ReviewQueueModel,
            key_attr="session_id",
            uuid_keys=True,
        )
        self.submission_reviews = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=SubmissionReviewModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.calibration_cohorts = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=CalibrationCohortModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.calibration_scores = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=CalibrationScoreModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.calibration_adjudications = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=CalibrationAdjudicationModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.audit_logs = SQLAuditLogList(session_factory=tenant_scoped)
        self.idempotency_cache = SQLIdempotencyCache(session_factory=session_factory)
        self.admin_policies = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=AdminPolicyModel,
            key_attr="tenant_id",
            uuid_keys=False,
        )
        self.tenant_configs = SQLRowMap(
            session_factory=session_factory,
            model_cls=TenantConfigModel,
            key_attr="tenant_id",
            uuid_keys=False,
        )
        self.sso_state = SQLRowMap(
            session_factory=session_factory,
            model_cls=SSOStateModel,
            key_attr="jti",
            uuid_keys=False,
        )
        self.tenant_databases = SQLRowMap(
            session_factory=session_factory,
            model_cls=TenantDatabaseRegistryModel,
            key_attr="tenant_id",
            uuid_keys=False,
        )
        self.candidate_workspace_artifacts = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=CandidateWorkspaceArtifactModel,
            key_attr="artifact_id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.candidate_workspace_artifact_revisions = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=CandidateWorkspaceArtifactRevisionModel,
            key_attr="revision_id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.candidate_workspace_staged_outputs = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=CandidateWorkspaceStagedOutputModel,
            key_attr="staged_output_id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.candidate_workspace_change_sets = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=CandidateWorkspaceChangeSetModel,
            key_attr="changeset_id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.candidate_workspace_messages = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=CandidateWorkspaceMessageModel,
            key_attr="message_id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.candidate_workspace_context_items = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=CandidateWorkspaceContextItemModel,
            key_attr="context_item_id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.candidate_workspace_tool_invocations = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=CandidateWorkspaceToolInvocationModel,
            key_attr="invocation_id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.llm_call_records = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=LLMCallRecordModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.job_runs = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=JobRunModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.job_attempts = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=JobAttemptModel,
            key_attr="id",
            uuid_keys=True,
            tenant_parent=(JobRunModel, "job_id"),
        )
        self.task_quality_signals = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=TaskQualitySignalModel,
            key_attr="task_family_id",
            uuid_keys=True,
        )
        self.assistant_feedback = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=AssistantFeedbackModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.interpretation_views = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=InterpretationViewModel,
            key_attr="view_id",
            uuid_keys=True,
        )
        self.context_injection_traces = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=ContextInjectionTraceModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.memory_entries = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=MemoryEntryModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.memory_chunks = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=MemoryChunkModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.session_memory_digests = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=SessionMemoryDigestModel,
            key_attr="session_id",
            uuid_keys=True,
        )
        self.fairness_smoke_runs = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=FairnessSmokeRunModel,
            key_attr="id",
            uuid_keys=True,
        )
        self.worker_heartbeats = SQLRowMap(
            session_factory=session_factory,
            model_cls=WorkerHeartbeatModel,
            key_attr="worker_id",
            uuid_keys=False,
        )
        self.case_datasets = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=CaseDatasetModel,
            key_attr="id",
            uuid_keys=True,
            tenant_parent=(CaseSpecModel, "case_id"),
        )
        self.session_deliverables = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=DeliverableModel,
            key_attr="id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.session_oral_responses = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=OralResponseModel,
            key_attr="id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )
        self.workspace_dictation_recordings = SQLRowMap(
            session_factory=tenant_scoped,
            model_cls=WorkspaceDictationRecordingModel,
            key_attr="receipt_id",
            uuid_keys=True,
            tenant_parent=(SessionModel, "session_id"),
        )

    def analytics_payloads_for_cohort_ids(
        self,
        cohort_ids: set[str],
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch-read global analytics rows for explicit candidate cohort ids."""

        models = (
            AnalyticsScoreCompletionModel,
            AnalyticsSessionSubmissionModel,
            AnalyticsReviewOverrideModel,
            AnalyticsAICallSummaryModel,
        )
        payloads = {model.__tablename__: [] for model in models}
        payloads[AnalyticsDeliveryEventModel.__tablename__] = []
        if not cohort_ids:
            return payloads
        with self._session_factory() as db:
            source_ids: dict[str, set[str]] = {}
            for model in models:
                rows = list(
                    db.execute(
                        select(model.__table__)
                        .where(model.cohort_id.in_(cohort_ids))
                        .order_by(model.id)
                    ).mappings()
                )
                payloads[model.__tablename__] = [dict(row) for row in rows]
                source_ids[model.__tablename__] = {
                    str(row["id"]) for row in rows
                }
            delivery_criteria = [
                and_(
                    AnalyticsDeliveryEventModel.source_table == source_table,
                    AnalyticsDeliveryEventModel.source_id.in_(ids),
                )
                for source_table, ids in source_ids.items()
                if ids
            ]
            if delivery_criteria:
                deliveries = list(
                    db.execute(
                        select(AnalyticsDeliveryEventModel.__table__)
                        .where(or_(*delivery_criteria))
                        .order_by(AnalyticsDeliveryEventModel.id)
                    ).mappings()
                )
                payloads[AnalyticsDeliveryEventModel.__tablename__] = [
                    dict(row) for row in deliveries
                ]
        return payloads

    def current_score_result(self, session_id: Any) -> dict[str, Any] | None:
        """Return the serving score result for a session (WS10 A3).

        Serving = the result whose ``score_run`` is ``status='completed'`` and
        ``is_current=true`` (there is no runless fallback). Returns
        ``None`` when the session has no results at all; raises a
        ``ScoreServingIntegrityError`` if results exist but none map to a
        completed current run (rule 6 — surface the corruption, never serve a
        stale non-current row).
        """
        key = _to_storage_key(session_id)
        with self._scores_session_factory() as db:
            if db.get_bind().dialect.name == "postgresql" and not db.in_transaction():
                db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            row = db.execute(
                select(ScoreResultModel, ScoreRunModel.id)
                .outerjoin(
                    ScoreRunModel,
                    and_(
                        ScoreRunModel.tenant_id == ScoreResultModel.tenant_id,
                        ScoreRunModel.id == ScoreResultModel.score_run_id,
                        ScoreRunModel.is_current.is_(True),
                        ScoreRunModel.status == "completed",
                    ),
                )
                .where(ScoreResultModel.session_id == key)
                # Prefer the serving row, but retain a non-serving row to detect
                # corruption in the same statement snapshot as the serving check.
                .order_by(ScoreRunModel.id.is_not(None).desc(), ScoreResultModel.id)
                .limit(1)
            ).one_or_none()
            if row is None:
                return None
            result, serving_run_id = row
            if serving_run_id is not None:
                from app.repositories.score_promotion_reads import serving_score_payload

                return serving_score_payload(db, result, self.scores._serialize_row(result))
            raise ScoreServingIntegrityError(
                f"session {key} has score results but no completed current run"
            )

    def score_result_for_run(self, session_id: Any, score_run_id: Any) -> dict[str, Any] | None:
        """Return the result a completed run produced for a session, current or not (L161)."""
        return score_result_for_run(self._scores_session_factory, self.scores._serialize_row, session_id, score_run_id)

    def current_serving_report(self, session_id: Any) -> dict[str, Any] | None:
        """Return the serving report for a session (WS10 A3 finding 4).

        The report is tied to the completed+current result — the same serving
        rule as :meth:`current_score_result`. Returns the report payload only
        when a completed current result exists (reports are written atomically
        with that result by :meth:`finalize_score_attempt`). Returns ``None``
        only when the session has **neither** a result nor a report; any other
        combination (results without a completed current run, a report without a
        backing result, a report whose embedded result id is not the serving
        result) raises ``ScoreServingIntegrityError`` (rule 6) rather than
        serving a stale or orphaned report.
        """
        key = _to_storage_key(session_id)
        with self._scores_session_factory() as db:
            serving_result = (
                select(ScoreResultModel.id)
                .join(
                    ScoreRunModel,
                    and_(
                        ScoreRunModel.tenant_id == ScoreResultModel.tenant_id,
                        ScoreRunModel.id == ScoreResultModel.score_run_id,
                    ),
                )
                .where(ScoreResultModel.session_id == key)
                .where(ScoreRunModel.is_current.is_(True))
                .where(ScoreRunModel.status == "completed")
                .order_by(ScoreResultModel.id)
                .limit(1)
                .scalar_subquery()
            )
            # Finalize writes all three together; read them in one statement so
            # READ COMMITTED cannot mix states from different score attempts.
            serving_result_id, report_payload, any_result = db.execute(
                select(
                    serving_result,
                    select(ReportModel.payload).where(ReportModel.session_id == key).limit(1).scalar_subquery(),
                    select(ScoreResultModel.id).where(ScoreResultModel.session_id == key).exists(),
                )
            ).one()

            return self._validated_serving_report(key, serving_result_id, report_payload, any_result)

    def current_serving_reports(self, session_ids: Iterable[Any] | Select, *, tenant_id: str) -> dict[str, dict[str, Any]]:
        from app.repositories.serving_report_reads import current_serving_reports

        return current_serving_reports(self._scores_session_factory, session_ids, tenant_id=tenant_id)

    @staticmethod
    def _validated_serving_report(key, serving_result_id, report_payload, any_result):
        if serving_result_id is not None:
            if report_payload is None:
                raise ScoreServingIntegrityError(
                    f"session {key} has a completed current result but no report"
                )
            # The report must track the serving result itself, not merely
            # coexist with one. A report left behind by a superseded attempt
            # keeps its own (now non-current) embedded result id; serving it
            # would hand consumers a stale report under the current result's
            # authority (WS10 A3 finding R3-2).
            embedded = report_payload.get("score_result") or {}
            embedded_id = embedded.get("id")
            if str(embedded_id) != str(serving_result_id):
                raise ScoreServingIntegrityError(
                    f"session {key} report tracks result {embedded_id!r}, but the "
                    f"serving result is {serving_result_id!r}"
                )
            return report_payload

        if any_result:
            raise ScoreServingIntegrityError(
                f"session {key} has score results but no completed current run"
            )
        if report_payload is not None:
            raise ScoreServingIntegrityError(
                f"session {key} has a report but no backing score result"
            )
        return None

    def finalize_score_attempt(
        self,
        *,
        tenant_id: str,
        session_id: Any,
        run_id: str,
        result_values: dict[str, Any],
        report_payload: dict[str, Any],
        scorer_version: str,
        model_id_served: str | None,
        projection_version: str | None = None,
        stream_position: int | None = None,
        employer_session_view_payload: dict[str, Any] | None = None,
        review_queue_payload: dict[str, Any] | None = None,
        fence: Callable[[Any], None] | None = None,
    ) -> None:
        """Persist a completed score attempt as one unit of work (WS10 A3).

        A single transaction — under a ``SELECT ... FOR UPDATE`` lock on the
        session row (serializing concurrent rescores; a no-op DB-level lock on
        SQLite) — inserts the result row, upserts the session's report, demotes
        prior runs, and promotes this run to ``completed`` + ``is_current``.
        Readers therefore never see the report ahead of the current flip.
        """
        now = _now()
        key = _to_storage_key(session_id)
        with self._scores_session_factory() as db:
            # GLOBAL LOCK ORDER: SESSION before JOB (finding R5-1). This unit of
            # work locks the session row here, then the owning job_runs row below
            # (the attempt fence). Every path that locks both — notably the
            # permanent-score-failure path in services/jobs.py — must take them in
            # this same order or PostgreSQL can deadlock.
            locked_session = lock_session(db, tenant_id, key)
            if locked_session is None:
                raise RuntimeError("session_not_found")
            if locked_session.status == "void":
                raise ScoreAttemptSupersededError(
                    f"score attempt cannot finalize because session is void: {key}"
                )

            # WS10 A3 fence (findings R3-1, R4-1). A worker whose lease expired can
            # wake late and try to finalize its run after a reclaim worker already
            # superseded it — either by terminalizing the run or by advancing its
            # owning job to a newer attempt. Two guards, both under the session
            # lock, close both races:
            #  * The owning job's attempt is validated under a row lock
            #    (``SELECT … FOR UPDATE``). A plain read — or an EXISTS embedded in
            #    the promote UPDATE — reads its own snapshot under READ COMMITTED,
            #    so a reclaim committing the next attempt concurrently could be
            #    missed and the stale run promoted anyway. The row lock serializes
            #    finalize against the reclaim's attempt-advance, and fails closed
            #    on a missing job (a run whose job row is gone cannot be verified).
            #  * The promote itself is a conditional UPDATE fenced on
            #    ``status='running'``; a concurrent terminalize (which takes no
            #    session or job lock) that beat the promote leaves it matching zero
            #    rows, so the whole transaction — staged result + report + demote —
            #    rolls back.
            run = db.execute(
                select(ScoreRunModel)
                .where(ScoreRunModel.tenant_id == tenant_id)
                .where(ScoreRunModel.id == run_id)
            ).scalar_one_or_none()
            if run is None:
                raise ScoreAttemptSupersededError(
                    f"score run {run_id} not found for session {key}"
                )

            # WS10 A3 (finding R4-2): the run, result, and report must all name
            # THIS session + run. The demote/promote are session-scoped, so a
            # run_id from another session (or a result/report built for a
            # different session or run) would otherwise cross-link rows under the
            # wrong session. A mismatch is a caller contract violation — fail
            # loudly (rule 6), never persist the inconsistent write.
            if str(run.session_id) != str(key):
                raise ValueError(
                    f"score run {run_id} belongs to session {run.session_id!r}, not {key!r}"
                )
            if str(result_values.get("session_id")) != str(key):
                raise ValueError(
                    f"result session_id {result_values.get('session_id')!r} != finalize session {key!r}"
                )
            if str(result_values.get("score_run_id")) != str(run_id):
                raise ValueError(
                    f"result score_run_id {result_values.get('score_run_id')!r} != finalize run {run_id!r}"
                )
            embedded_result = (report_payload or {}).get("score_result") or {}
            if str((report_payload or {}).get("session_id")) != str(key):
                raise ValueError(
                    f"report session_id {(report_payload or {}).get('session_id')!r} != finalize session {key!r}"
                )
            if str(embedded_result.get("id")) != str(result_values.get("id")):
                raise ValueError("report score_result.id != the result being finalized")
            # The report's embedded run linkage is required, not optional: it is
            # what ties the report to THIS attempt (finding R5-2). A report that
            # omits score_run_id, or names a different run, is rejected.
            if str(embedded_result.get("score_run_id")) != str(run_id):
                raise ValueError("report score_result.score_run_id != finalize run")
            if employer_session_view_payload is not None:
                if str(employer_session_view_payload.get("session_id")) != str(key):
                    raise ValueError(
                        "employer session view session_id != finalize session"
                    )
                if str(employer_session_view_payload.get("tenant_id")) != tenant_id:
                    raise ValueError(
                        "employer session view tenant_id != finalize tenant"
                    )
            if review_queue_payload is not None:
                if str(review_queue_payload.get("session_id")) != str(key):
                    raise ValueError("review queue session_id != finalize session")
                review_tenant_id = review_queue_payload.get(
                    "tenant_id", review_queue_payload.get("organization_id")
                )
                if str(review_tenant_id) != tenant_id:
                    raise ValueError("review queue tenant_id != finalize tenant")
            if fence is not None:
                fence(db)
            from app.repositories.score_attempt_guard import guard_job_attempt
            guard_job_attempt(db, run, tenant_id)

            values = dict(result_values)
            values["tenant_id"] = tenant_id
            db.add(ScoreResultModel(**values))

            report_row = db.execute(
                select(ReportModel)
                .where(ReportModel.tenant_id == tenant_id)
                .where(ReportModel.session_id == key)
            ).scalar_one_or_none()
            if report_row is None:
                db.add(
                    ReportModel(
                        session_id=key,
                        tenant_id=tenant_id,
                        payload=report_payload,
                        projection_version=projection_version,
                        stream_position=stream_position,
                        created_at=now,
                        updated_at=now,
                    )
                )
            else:
                report_row.payload = report_payload
                report_row.projection_version = projection_version
                report_row.stream_position = stream_position
                report_row.updated_at = now

            if employer_session_view_payload is not None:
                if not projection_version:
                    raise ValueError("employer session view requires projection_version")
                employer_row = db.execute(
                    select(EmployerSessionViewModel)
                    .where(EmployerSessionViewModel.tenant_id == tenant_id)
                    .where(EmployerSessionViewModel.session_id == key)
                ).scalar_one_or_none()
                if employer_row is None:
                    db.add(
                        EmployerSessionViewModel(
                            session_id=key,
                            tenant_id=tenant_id,
                            payload=employer_session_view_payload,
                            projection_version=projection_version,
                            stream_position=stream_position,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                else:
                    employer_row.payload = employer_session_view_payload
                    employer_row.projection_version = projection_version
                    employer_row.stream_position = stream_position
                    employer_row.updated_at = now

            if review_queue_payload is not None:
                review_row = db.execute(
                    select(ReviewQueueModel)
                    .where(ReviewQueueModel.tenant_id == tenant_id)
                    .where(ReviewQueueModel.session_id == key)
                ).scalar_one_or_none()
                review_values = self.review_queue._values_for_write(
                    key,
                    review_queue_payload,
                )
                if review_row is None:
                    db.add(ReviewQueueModel(**review_values))
                else:
                    for attr_name, value in review_values.items():
                        setattr(review_row, attr_name, value)

            db.execute(
                update(ScoreRunModel)
                .where(ScoreRunModel.tenant_id == tenant_id)
                .where(ScoreRunModel.session_id == key)
                .where(ScoreRunModel.id != run_id)
                .values(is_current=False)
            )

            promoted = db.execute(
                update(ScoreRunModel)
                .where(ScoreRunModel.tenant_id == tenant_id)
                .where(ScoreRunModel.session_id == key)
                .where(ScoreRunModel.id == run_id)
                .where(ScoreRunModel.status == "running")
                .values(
                    status="completed",
                    is_current=True,
                    scorer_version=scorer_version,
                    model_id_served=model_id_served,
                )
            )
            if promoted.rowcount != 1:
                raise ScoreAttemptSupersededError(
                    f"score run {run_id} could not be promoted for session {key} — "
                    "a lease reclaim terminalized it before this finalize"
                )
            db.commit()

    def finalize_score_session_materialization(
        self,
        *,
        tenant_id: str,
        session_id: Any,
        expected_status: str,
        expected_final_response: str | None,
        completed_status: str,
        completed_final_response: str | None,
        completed_updated_at: datetime,
        employer_session_view_payload: dict[str, Any],
        projection_version: str,
        stream_position: int | None,
        fence: Callable[[Any], None] | None = None,
    ) -> None:
        """Advance session state and its employer projection atomically."""
        key = _to_storage_key(session_id)
        now = _now()
        with self._scores_session_factory() as db:
            session_row = db.execute(
                select(SessionModel)
                .where(SessionModel.tenant_id == tenant_id)
                .where(SessionModel.id == key)
                .with_for_update()
            ).scalar_one_or_none()
            if session_row is None:
                raise RuntimeError("session_not_found")
            if (
                session_row.status != expected_status
                or session_row.final_response != expected_final_response
            ):
                raise ScoreAttemptSupersededError(
                    f"session {key} changed before score materialization completed"
                )

            employer_row = db.execute(
                select(EmployerSessionViewModel)
                .where(EmployerSessionViewModel.tenant_id == tenant_id)
                .where(EmployerSessionViewModel.session_id == key)
                .with_for_update()
            ).scalar_one_or_none()
            if employer_row is None:
                raise RuntimeError("employer_session_view_not_found")
            if employer_row.payload.get("session_status") != expected_status:
                raise ScoreAttemptSupersededError(
                    f"employer session view {key} changed before score materialization completed"
                )
            if employer_session_view_payload.get("session_status") != completed_status:
                raise ValueError(
                    "employer session view session_status != completed session status"
                )

            if fence is not None:
                fence(db)
            session_row.status = completed_status
            session_row.final_response = completed_final_response
            session_row.updated_at = completed_updated_at
            employer_row.payload = deepcopy(employer_session_view_payload)
            employer_row.projection_version = projection_version
            employer_row.stream_position = stream_position
            employer_row.updated_at = now
            db.commit()

    def put_idempotent(self, scope: str, key: str, payload: dict[str, Any]) -> None:
        self.idempotency_cache.put(scope, key, payload)

    def get_idempotent(self, scope: str, key: str) -> dict[str, Any] | None:
        return self.idempotency_cache.get(scope, key)
