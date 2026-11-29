from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.columns import _utc_now


class ExportRunModel(Base):
    __tablename__ = "export_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "session_id"],
            ["sessions.tenant_id", "sessions.id"],
            name="fk_export_runs_session_tenant",
        ),
    )

    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class AdminPolicyModel(Base):
    __tablename__ = "admin_policies"

    tenant_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    raw_content_default_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    default_retention_ttl_days: Mapped[int] = mapped_column(Integer, default=1095)
    max_retention_ttl_days: Mapped[int] = mapped_column(Integer, default=1095)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
