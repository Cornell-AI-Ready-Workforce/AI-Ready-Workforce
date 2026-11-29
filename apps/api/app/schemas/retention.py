from __future__ import annotations

from datetime import datetime

from pydantic import (
    BaseModel,
    Field,
)
from app.schemas.common import organization_id_field


class AdminPolicy(BaseModel):
    tenant_id: str = organization_id_field()
    raw_content_default_opt_in: bool = False
    default_retention_ttl_days: int = 1095
    max_retention_ttl_days: int = 1095


class AdminPolicyUpdateRequest(BaseModel):
    raw_content_default_opt_in: bool | None = None
    default_retention_ttl_days: int | None = None
    max_retention_ttl_days: int | None = None


class PurgeExpiredRequest(BaseModel):
    dry_run: bool = False


class PurgeExpiredSessionProof(BaseModel):
    session_id: str
    expired_at: datetime
    retention_ttl_days: int
    final_response_purged: bool = False
    deliverables_purged: int = 0
    oral_responses_purged: int = 0
    workspace_dictation_recordings_purged: int = 0
    artifact_revisions_purged: int = 0
    context_quotes_purged: int = 0
    event_payloads_purged: int = 0
    llm_call_bodies_purged: int = 0
    feedback_instances_purged: int = 0
    feedback_chat_messages_purged: int = 0
    post_purge_verified: bool = False
    remaining_raw_content_fields: list[str] = Field(default_factory=list)


class PurgeExpiredResponse(BaseModel):
    purge_run_id: str
    purged_sessions: int
    purged_session_ids: list[str] = Field(default_factory=list)
    proof: list[PurgeExpiredSessionProof] = Field(default_factory=list)
    dry_run: bool
