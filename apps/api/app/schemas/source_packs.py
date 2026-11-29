from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    Field,
)
from app.schemas.common import organization_id_field


SourcePackStatus = Literal["draft", "approved", "deprecated"]


SourcePackType = Literal["facilitator_feedback", "rubric_reference", "program_material", "mock_assessment_data"]


ReviewerNoteVisibility = Literal["staff_only", "packet_included", "hidden"]


class SourcePackMaterial(BaseModel):
    id: str
    title: str
    content: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class SourcePackCreate(BaseModel):
    title: str
    description: str = ""
    source_type: SourcePackType = "program_material"
    materials: list[SourcePackMaterial] = Field(default_factory=list)
    permissions: dict[str, Any] = Field(default_factory=dict)
    retention_ttl_days: int | None = Field(default=None, ge=1)
    reviewer_note_visibility: ReviewerNoteVisibility = "staff_only"


class MockSourcePackCreateRequest(BaseModel):
    template_id: str
    preset_id: str = "retention_drop"
    company_context: str = "Synthetic B2B SaaS product team"
    stakeholder_request: str = "Investigate why 30-day retention dropped in the mock cohort."
    metric: str = "30-day retention"
    business_constraint: str = "Use only generated synthetic assessment data."
    difficulty: Literal["entry_level", "mid_level", "senior"] = "mid_level"


class SourcePackUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    source_type: SourcePackType | None = None
    materials: list[SourcePackMaterial] | None = None
    permissions: dict[str, Any] | None = None
    retention_ttl_days: int | None = Field(default=None, ge=1)
    reviewer_note_visibility: ReviewerNoteVisibility | None = None
    status: SourcePackStatus | None = None


class SourcePackApproveRequest(BaseModel):
    review_note: str | None = None


class SourcePack(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    title: str
    description: str = ""
    source_type: SourcePackType = "program_material"
    materials: list[SourcePackMaterial] = Field(default_factory=list)
    permissions: dict[str, Any] = Field(default_factory=dict)
    retention_ttl_days: int | None = None
    reviewer_note_visibility: ReviewerNoteVisibility = "staff_only"
    status: SourcePackStatus = "draft"
    review_note: str | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
