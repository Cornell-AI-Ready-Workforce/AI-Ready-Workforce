from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import ColumnElement

from app.db.base import Base
from app.models.columns import _utc_now


class AssessmentRunModel(Base):
    __tablename__ = "assessment_runs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_assessment_runs_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "task_family_id"],
            ["task_families.tenant_id", "task_families.id"],
            name="fk_assessment_runs_task_family_tenant",
        ),
        Index("ix_assessment_runs_tenant_task_family", "tenant_id", "task_family_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str] = mapped_column("tenant_id", String(100), index=True)
    task_family_id: Mapped[str] = mapped_column(String(36), index=True)
    attempt_keys: Mapped[list] = mapped_column(JSON, default=list)
    policy: Mapped[dict] = mapped_column(JSON, default=dict)
    title: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), index=True)
    panel_study: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class _StudyEntryParticipantId(ColumnElement[str]):
    type = Text()
    inherit_cache = True


@compiles(_StudyEntryParticipantId, "postgresql")
def _study_entry_participant_id_postgresql(element, compiler, **kw):
    return "(launch_metadata -> 'external_ref') ->> 'participant_id'"


@compiles(_StudyEntryParticipantId, "sqlite")
def _study_entry_participant_id_sqlite(element, compiler, **kw):
    # SQLite before 3.38 supports JSON1 extraction but not the arrow operators.
    return "json_extract(launch_metadata, '$.external_ref.participant_id')"


class AssessmentParticipantModel(Base):
    __tablename__ = "assessment_participants"
    # Internal index key: keep it out of store payloads and exported records.
    __mapper_args__ = {"exclude_properties": ["study_entry_participant_id"]}
    __table_args__ = (
        Column("study_entry_participant_id", Text,
               Computed(_StudyEntryParticipantId(), persisted=True)),
        UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_assessment_participants_tenant_id_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["assessment_runs.tenant_id", "assessment_runs.id"],
            name="fk_assessment_participants_run_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "task_family_id"],
            ["task_families.tenant_id", "task_families.id"],
            name="fk_assessment_participants_task_family_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_assessment_participants_session_tenant",
        ),
        Index("ix_assessment_participants_tenant_run", "tenant_id", "run_id"),
        Index(
            "ix_assessment_participants_tenant_task_family",
            "tenant_id",
            "task_family_id",
        ),
        Index("ix_assessment_participants_tenant_session", "tenant_id", "session_id"),
        Index("ix_assessment_participants_tenant_group", "tenant_id", "attempt_group_id"),
        Index("ix_assessment_participants_tenant_source", "tenant_id", "source_session_id"),
        Index("ix_assessment_participants_study_entry", "tenant_id", "run_id",
              "study_entry_participant_id",
              text("created_at DESC"), postgresql_where=text("source_session_id IS NULL")),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str] = mapped_column("tenant_id", String(100), index=True)
    run_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    task_family_id: Mapped[str] = mapped_column(String(36), index=True)
    is_preview: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    session_id: Mapped[str | None] = mapped_column(String(36), unique=True, index=True, nullable=True)
    participant_label: Mapped[str] = mapped_column(String(255))
    participant_email: Mapped[str] = mapped_column(String(255), index=True)
    launch_token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    launch_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    attempt_group_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    attempt_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempt_role: Mapped[str] = mapped_column(String(32), default="single")
    source_session_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source_pack_variant: Mapped[str | None] = mapped_column(String(64), nullable=True)
    feedback_condition: Mapped[str | None] = mapped_column(String(32), nullable=True)
    launch_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    score_job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    launched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    debrief_viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class ScenarioRegistrationModel(Base):
    """Operator-only global catalog; the master content remains tenant owned."""
    __tablename__ = "scenario_registrations"
    __table_args__ = (
        ForeignKeyConstraint(["library_tenant_id", "id"], ["task_families.tenant_id", "task_families.id"], name="fk_scenario_library_family"),
        CheckConstraint("(availability = 'all' AND organization_id IS NULL) OR (availability = 'restricted' AND organization_id IS NOT NULL)", name="ck_scenario_availability"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    library_tenant_id: Mapped[str] = mapped_column(String(100))
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    availability: Mapped[str] = mapped_column(String(16))
    organization_id: Mapped[str | None] = mapped_column(String(100), ForeignKey("organizations.id"), nullable=True)


class ScenarioAssignmentModel(Base):
    __tablename__ = "scenario_assignments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_scenario_assignments_tenant_id_id"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_scenario_assignment_retry"),
        CheckConstraint("mode IN ('pinned','follow_latest')", name="ck_scenario_assignment_mode"),
        ForeignKeyConstraint(["tenant_id", "task_family_id"], ["task_families.tenant_id", "task_families.id"], name="fk_assignment_family"),
        ForeignKeyConstraint(["tenant_id", "run_id"], ["assessment_runs.tenant_id", "assessment_runs.id"], name="fk_assignment_run"),
        Index("uq_active_tryout_key", "tenant_id", "tryout_key", unique=True,
              postgresql_where=text("removed_at IS NULL AND tryout_key IS NOT NULL"),
              sqlite_where=text("removed_at IS NULL AND tryout_key IS NOT NULL")),
        Index("uq_scenario_assignment_active", "tenant_id", "scenario_id", unique=True, postgresql_where=text("removed_at IS NULL"), sqlite_where=text("removed_at IS NULL")),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    scenario_id: Mapped[str] = mapped_column(String(36))
    scenario_slug: Mapped[str] = mapped_column(String(120))
    scenario_name: Mapped[str] = mapped_column(String(255))
    source_version: Mapped[int] = mapped_column(Integer)
    tryout_key: Mapped[str | None] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(Text, default='pinned', server_default='pinned')
    task_family_id: Mapped[str] = mapped_column(String(36))
    run_id: Mapped[str] = mapped_column(String(36))
    task_count: Mapped[int] = mapped_column(Integer)
    total_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    assigned_by: Mapped[str] = mapped_column(String(255))
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))


class ScenarioCopyModel(Base):
    __tablename__ = 'scenario_copies'
    __table_args__ = (
        ForeignKeyConstraint(['tenant_id', 'assignment_id'], ['scenario_assignments.tenant_id', 'scenario_assignments.id'],
                             name='fk_scenario_copy_assignment'),
    )
    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True, index=True)
    task_family_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    assignment_id: Mapped[str] = mapped_column(String(36))
    source_version: Mapped[int] = mapped_column(Integer)
    family_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    created_by: Mapped[str] = mapped_column(String(255))


class ScenarioRevisionModel(Base):
    """Append-only history of a library scenario's submitted bundles."""
    __tablename__ = "scenario_revisions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_scenario_revisions_tenant_id_id"),
        UniqueConstraint("tenant_id", "task_family_id", "version", name="uq_scenario_revision_version"),
        ForeignKeyConstraint(["tenant_id", "task_family_id"], ["task_families.tenant_id", "task_families.id"], name="fk_scenario_revision_family"),
        CheckConstraint("version >= 1", name="ck_scenario_revision_version"),
        CheckConstraint("(import_idempotency_key IS NULL) = (import_fingerprint IS NULL)", name="ck_scenario_revision_import"),
        Index("uq_scenario_revision_import_key", "tenant_id", "import_idempotency_key", unique=True,
              postgresql_where=text("import_idempotency_key IS NOT NULL"), sqlite_where=text("import_idempotency_key IS NOT NULL")),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    task_family_id: Mapped[str] = mapped_column(String(36))
    version: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    # Canonical JSON of the bundle exactly as submitted; runtime content lives in the family rows.
    bundle: Mapped[str] = mapped_column(Text)
    actor_subject: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    reverted_from_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    import_idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # sha256 of the whole import request (bundle, slug, availability, organization).
    import_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)


class EmployeeUploadBatchModel(Base):
    __tablename__ = "employee_upload_batches"
    __table_args__ = (
        Index("ix_employee_upload_batches_tenant_scenario", "tenant_id", "scenario_id"),
        UniqueConstraint("tenant_id", "id", name="uq_employee_batches_tenant_id_id"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_employee_batch_retry"),
        ForeignKeyConstraint(["tenant_id", "assignment_id"], ["scenario_assignments.tenant_id", "scenario_assignments.id"], name="fk_employee_batch_assignment"),
        ForeignKeyConstraint(["tenant_id", "run_id"], ["assessment_runs.tenant_id", "assessment_runs.id"], name="fk_employee_batch_run"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    assignment_id: Mapped[str] = mapped_column(String(36))
    scenario_id: Mapped[str] = mapped_column(String(36))
    scenario_name: Mapped[str] = mapped_column(String(255))
    run_id: Mapped[str] = mapped_column(String(36))
    file_name: Mapped[str] = mapped_column(String(255))
    uploaded_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    links_issued: Mapped[int] = mapped_column(Integer)
    skipped_duplicate_count: Mapped[int] = mapped_column(Integer)
    skipped_other_domain_count: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))


class EmployeeLinkModel(Base):
    __tablename__ = "employee_links"
    __table_args__ = (
        Index("ix_employee_links_tenant_batch_row", "tenant_id", "batch_id", "row_number"),
        UniqueConstraint("tenant_id", "email", name="uq_employee_email_first_batch"),
        ForeignKeyConstraint(["tenant_id", "participant_id"], ["assessment_participants.tenant_id", "assessment_participants.id"], name="fk_employee_link_participant"),
        ForeignKeyConstraint(["tenant_id", "batch_id"], ["employee_upload_batches.tenant_id", "employee_upload_batches.id"], name="fk_employee_link_batch"),
    )
    participant_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    batch_id: Mapped[str] = mapped_column(String(36))
    email: Mapped[str] = mapped_column(String(255))
    row_number: Mapped[int] = mapped_column(Integer)
