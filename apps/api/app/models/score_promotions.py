"""Private saved rows for an operator serving change."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKeyConstraint, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.columns import _utc_now


class ScorePromotionModel(Base):
    __tablename__ = "score_promotions"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "session_id"], ["sessions.tenant_id", "sessions.id"],
                             name="fk_score_promotions_session"),
        ForeignKeyConstraint(["tenant_id", "prior_run_id"], ["score_runs.tenant_id", "score_runs.id"],
                             name="fk_score_promotions_prior_run"),
        ForeignKeyConstraint(["tenant_id", "promoted_run_id"], ["score_runs.tenant_id", "score_runs.id"],
                             name="fk_score_promotions_promoted_run"),
    )

    session_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), index=True)
    prior_run_id: Mapped[str] = mapped_column(String(36))
    promoted_run_id: Mapped[str] = mapped_column(String(36))
    saved_report: Mapped[dict] = mapped_column(JSON)
    saved_view: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
