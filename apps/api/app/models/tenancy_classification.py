"""Tenancy classification for every SQLAlchemy model.

The classification defines which tables carry tenant data. Tenant-owned
tables require tenant-scoped queries and forced row-level security.
``apps/api/scripts/check_tenant_coverage.py`` checks model coverage.

Adding a new model without classifying it here will fail the coverage gate.
"""

from __future__ import annotations

from enum import Enum


class TenancyKind(str, Enum):
    TENANT_OWNED = "tenant_owned"
    """Operational rows owned by a single tenant. Must carry an indexed,
    non-null ``tenant_id`` column (rubrics use their existing owner column,
    which permits legacy NULL rows). Subject to RLS."""

    GLOBAL_SHARED = "global_shared"
    """Platform-wide rows with no tenant ownership (e.g. the tenant registry
    itself, worker process state). Allowlisted explicitly."""

    IDENTITY = "identity"
    """Auth, user, and membership tables. Users may belong to multiple
    organizations via memberships; their primary identity record is global
    even when their per-tenant role assignments are not."""

    JOIN_OR_DERIVED = "join_or_derived"
    """Tables whose tenant semantics are documented per-table — either a
    mixed global/tenant owner or a composite scope key."""


MODEL_TENANCY: dict[str, TenancyKind] = {
    # Identity / membership
    "UserModel": TenancyKind.IDENTITY,
    "UserIdentityModel": TenancyKind.IDENTITY,
    "MembershipModel": TenancyKind.IDENTITY,
    "OrgInviteModel": TenancyKind.IDENTITY,
    "SyntheticStaffAccessModel": TenancyKind.IDENTITY,
    "OperatorApiKeyModel": TenancyKind.GLOBAL_SHARED,
    # Tenant registry & global-shared platform tables
    "ScenarioRegistrationModel": TenancyKind.GLOBAL_SHARED,
    "ScenarioAssignmentModel": TenancyKind.TENANT_OWNED,
    "ScenarioCopyModel": TenancyKind.TENANT_OWNED,
    "ScenarioRevisionModel": TenancyKind.TENANT_OWNED,
    "EmployeeUploadBatchModel": TenancyKind.TENANT_OWNED,
    "EmployeeLinkModel": TenancyKind.TENANT_OWNED,
    "OrganizationModel": TenancyKind.GLOBAL_SHARED,
    "WorkerHeartbeatModel": TenancyKind.GLOBAL_SHARED,
    "JobDispatchSummaryModel": TenancyKind.GLOBAL_SHARED,
    "TenantPublicProfileModel": TenancyKind.GLOBAL_SHARED,
    "TenantDatabaseRegistryModel": TenancyKind.GLOBAL_SHARED,
    "LLMAccountingRejectionModel": TenancyKind.GLOBAL_SHARED,
    "PlatformOperatorAuditLogModel": TenancyKind.GLOBAL_SHARED,
    # Phase 2B.4 analytics — pseudonymous, cross-tenant aggregates only.
    "AnalyticsScoreCompletionModel": TenancyKind.GLOBAL_SHARED,
    "AnalyticsSessionSubmissionModel": TenancyKind.GLOBAL_SHARED,
    "AnalyticsReviewOverrideModel": TenancyKind.GLOBAL_SHARED,
    "AnalyticsAICallSummaryModel": TenancyKind.GLOBAL_SHARED,
    "AnalyticsDeliveryEventModel": TenancyKind.GLOBAL_SHARED,
    # Idempotency cache uses (scope, key) where scope encodes tenant context.
    "IdempotencyCacheModel": TenancyKind.JOIN_OR_DERIVED,
    # Tenant-owned operational tables
    "RubricModel": TenancyKind.TENANT_OWNED,
    "TenantConfigModel": TenancyKind.TENANT_OWNED,
    "SSOStateModel": TenancyKind.TENANT_OWNED,
    "StaffSetupTokenModel": TenancyKind.TENANT_OWNED,
    "BusinessContextPackModel": TenancyKind.TENANT_OWNED,
    "GeneratorConversationModel": TenancyKind.TENANT_OWNED,
    "GeneratorIdempotencyLedgerModel": TenancyKind.TENANT_OWNED,
    "SourcePackModel": TenancyKind.TENANT_OWNED,
    "CaseSpecModel": TenancyKind.TENANT_OWNED,
    "TaskFamilyModel": TenancyKind.TENANT_OWNED,
    "FeedbackChatMessageModel": TenancyKind.TENANT_OWNED,
    "SessionModel": TenancyKind.TENANT_OWNED,
    "EventLogModel": TenancyKind.TENANT_OWNED,
    "SessionSegmentModel": TenancyKind.TENANT_OWNED,
    "SessionClassifiedActionModel": TenancyKind.TENANT_OWNED,
    "ScoreResultModel": TenancyKind.TENANT_OWNED,
    "ScoreRunModel": TenancyKind.TENANT_OWNED,
    "ScorePromotionModel": TenancyKind.TENANT_OWNED,
    "StepsJudgeCheckpointModel": TenancyKind.TENANT_OWNED,
    "LLMCallRecordModel": TenancyKind.TENANT_OWNED,
    "ReportModel": TenancyKind.TENANT_OWNED,
    "EmployerSessionViewModel": TenancyKind.TENANT_OWNED,
    "HumanReviewModel": TenancyKind.TENANT_OWNED,
    "AppealRequestModel": TenancyKind.TENANT_OWNED,
    "AssessmentRunModel": TenancyKind.TENANT_OWNED,
    "AssessmentParticipantModel": TenancyKind.TENANT_OWNED,
    "EmailDeliveryModel": TenancyKind.TENANT_OWNED,
    "EmailDeliveryEventModel": TenancyKind.TENANT_OWNED,
    "ExportRunModel": TenancyKind.TENANT_OWNED,
    "RedTeamRunModel": TenancyKind.TENANT_OWNED,
    "ReleaseGateSnapshotModel": TenancyKind.TENANT_OWNED,
    "ReviewQueueModel": TenancyKind.TENANT_OWNED,
    "SubmissionReviewModel": TenancyKind.TENANT_OWNED,
    "EvidencePacketModel": TenancyKind.TENANT_OWNED,
    "CalibrationCohortModel": TenancyKind.TENANT_OWNED,
    "CalibrationScoreModel": TenancyKind.TENANT_OWNED,
    "CalibrationAdjudicationModel": TenancyKind.TENANT_OWNED,
    "AdminPolicyModel": TenancyKind.TENANT_OWNED,
    "CandidateWorkspaceArtifactModel": TenancyKind.TENANT_OWNED,
    "CandidateWorkspaceArtifactRevisionModel": TenancyKind.TENANT_OWNED,
    "CandidateWorkspaceStagedOutputModel": TenancyKind.TENANT_OWNED,
    "CandidateWorkspaceChangeSetModel": TenancyKind.TENANT_OWNED,
    "CandidateWorkspaceMessageModel": TenancyKind.TENANT_OWNED,
    "CandidateWorkspaceContextItemModel": TenancyKind.TENANT_OWNED,
    "CandidateWorkspaceToolInvocationModel": TenancyKind.TENANT_OWNED,
    "JobRunModel": TenancyKind.TENANT_OWNED,
    "JobAttemptModel": TenancyKind.TENANT_OWNED,
    "AuditLogModel": TenancyKind.TENANT_OWNED,
    "TaskQualitySignalModel": TenancyKind.TENANT_OWNED,
    "AssistantFeedbackModel": TenancyKind.TENANT_OWNED,
    "InterpretationViewModel": TenancyKind.TENANT_OWNED,
    "ContextInjectionTraceModel": TenancyKind.TENANT_OWNED,
    "MemoryEntryModel": TenancyKind.TENANT_OWNED,
    "MemoryChunkModel": TenancyKind.TENANT_OWNED,
    "SessionMemoryDigestModel": TenancyKind.TENANT_OWNED,
    "FairnessSmokeRunModel": TenancyKind.TENANT_OWNED,
    "CaseDatasetModel": TenancyKind.TENANT_OWNED,
    "DeliverableModel": TenancyKind.TENANT_OWNED,
    "OralResponseModel": TenancyKind.TENANT_OWNED,
    "WorkspaceDictationRecordingModel": TenancyKind.TENANT_OWNED,
}


def tenant_owner_column(model: type):
    """Use the existing rubric owner column for tenant selection."""
    name = "owner_tenant_id" if model.__name__ == "RubricModel" else "tenant_id"
    return model.__table__.columns.get(name)


# Keep the backfill allowlist empty. The coverage gate warns for listed
# models and requires a valid owner column for all other tenant-owned models.
PENDING_TENANT_ID_BACKFILL: frozenset[str] = frozenset()


# Tests pin the size of the allowlist. Reuse this gate for staged owner-column migrations.
EXPECTED_PENDING_TENANT_ID_BACKFILL_COUNT: int = 0
