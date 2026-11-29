from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    Field,
)
from app.schemas.common import organization_id_field


MemoryLayer = Literal["org", "content", "episode"]


MemorySourceType = Literal["admin_approved", "model_inferred"]


MemoryStatus = Literal["proposed", "reviewed", "approved", "active", "deprecated"]


MemoryConsumer = Literal["assistant", "evaluator", "codesign"]


class MemoryEntryBase(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    tenant_id: str = organization_id_field()
    layer: MemoryLayer
    source_entity_type: str
    source_entity_id: str
    source_type: MemorySourceType
    status: MemoryStatus
    visibility_scope: list[str] = Field(default_factory=list)
    created_by: str | None = None
    reviewed_by: str | None = None
    policy_version: str | None = None
    change_reason: str | None = None


class MemoryEntry(MemoryEntryBase):
    text_content: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class MemoryEntryRead(MemoryEntryBase):
    """A GET /v1/memory/entries item. An entry over a retired score has null text and metadata (L539)."""

    text_content: str | None
    metadata_json: dict[str, Any] | None
    # The timestamps repeat MemoryEntry so the fields keep their order.
    created_at: datetime
    updated_at: datetime
    score_status: str | None = None


class MemoryEntryListResponse(BaseModel):
    items: list[MemoryEntryRead] = Field(default_factory=list)


class MemoryChunk(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    memory_entry_id: UUID
    tenant_id: str = organization_id_field()
    chunk_index: int
    text_content: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    fts_document: str
    embedding: list[float] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class SessionMemoryDigest(BaseModel):
    session_id: UUID
    tenant_id: str = organization_id_field()
    summary_text: str
    facts_json: dict[str, Any] = Field(default_factory=dict)
    risk_signals: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    last_event_offset: int = 0
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class MemoryAssemblerRequest(BaseModel):
    tenant_id: str = organization_id_field()
    actor_role: str
    consumer: MemoryConsumer
    query_text: str
    session_id: UUID | None = None
    token_budget_override: int | None = None
    max_chunks_override: int | None = None


class ContextInjectionTrace(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    session_id: UUID
    tenant_id: str = organization_id_field()
    agent_type: str
    actor_role: str
    mode: str
    context_keys: list[str] = Field(default_factory=list)
    precedence_order: list[str] = Field(
        default_factory=lambda: [
            "task_rubric",
            "org_policy",
            "role_profile",
            "learner_progress",
            "aggregated_insights",
        ]
    )
    policy_version: str | None = None
    memory_entry_ids: list[UUID] = Field(default_factory=list)
    chunk_ids: list[UUID] = Field(default_factory=list)
    ranking_features: dict[str, Any] = Field(default_factory=dict)
    query_text: str | None = None
    token_budget: int | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ContextInjectionTraceListResponse(BaseModel):
    items: list[ContextInjectionTrace] = Field(default_factory=list)
