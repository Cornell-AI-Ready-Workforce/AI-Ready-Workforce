"""Private, tenant-owned validated judge dimensions for one logical score job."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKeyConstraint, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.columns import _utc_now


class StepsJudgeCheckpointModel(Base):
    __tablename__ = "steps_judge_checkpoints"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "session_id"], ["sessions.tenant_id", "sessions.id"],
                             name="fk_steps_checkpoint_session", ondelete="CASCADE"),
        ForeignKeyConstraint(["tenant_id", "job_id"], ["job_runs.tenant_id", "job_runs.id"],
                             name="fk_steps_checkpoint_job", ondelete="CASCADE"),
        ForeignKeyConstraint(["tenant_id", "source_score_run_id"], ["score_runs.tenant_id", "score_runs.id"],
                             name="fk_steps_checkpoint_source_run"),
        CheckConstraint("dimension IN ('description','delegation','discernment','diligence')",
                        name="ck_steps_checkpoint_dimension"),
        CheckConstraint("payload_version > 0 AND source_job_attempt > 0", name="ck_steps_checkpoint_versions"),
    )
    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dimension: Mapped[str] = mapped_column(String(32), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(36))
    source_score_run_id: Mapped[str] = mapped_column(String(36))
    source_job_attempt: Mapped[int] = mapped_column(Integer)
    payload_version: Mapped[int] = mapped_column(Integer)
    binding_sha256: Mapped[str] = mapped_column(String(64))
    binding_manifest: Mapped[dict] = mapped_column(JSON)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
