from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from app.schemas.common import organization_id_field


class FairnessSmokeRunCreate(BaseModel):
    scope: str = "tenant_recent"
    include_language_proxy: bool = True
    target_session_id: UUID | None = None


class FairnessSmokeRun(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    scope: str
    status: str = "completed"
    created_by: str | None = None
    submitted_job_id: UUID | None = None
    request_id: str | None = None
    target_session_id: UUID | None = None
    evidence_refs: dict[str, Any] = Field(default_factory=dict)
    # L539: a list item over a retired score has a null summary and score_status scoring_protocol_retired.
    summary: dict[str, Any] | None = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    score_status: str | None = None
