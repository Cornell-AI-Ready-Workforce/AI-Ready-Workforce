from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from app.schemas.scenarios import AssignedScenario
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
)
from app.schemas.common import organization_id_field
from app.schemas.jobs import SLOProbeResult


class OperatorTenantUsage(BaseModel):
    window_days: Literal[30] = 30
    sessions: int = Field(ge=0)
    emails_sent: int = Field(ge=0)
    reports_available: int = Field(ge=0)


class OperatorTenantReadError(BaseModel):
    code: str
    detail: str


class OperatorTenantRead(BaseModel):
    assigned_scenario_count: int = 0
    assigned_scenarios: list[AssignedScenario] = Field(default_factory=list)
    allowed_email_domain: str | None = None
    created_at: datetime | None = None
    # The organization's lifecycle; `status` below is the read's own outcome.
    organization_status: Literal["active", "suspended", "archived"] | None = None
    staff_count: int | None = Field(default=None, ge=0)
    entered_count: int | None = Field(default=None, ge=0)
    completed_count: int | None = Field(default=None, ge=0)
    last_activity_at: datetime | None = None
    portal_activity_error: OperatorTenantReadError | None = None
    organization_id: str
    slug: str
    name: str
    kind: str
    isolation_tier: Literal["shared", "isolated_data", "dedicated"] | None
    status: Literal["available", "unavailable", "error"]
    health: SLOProbeResult | None = None
    usage: OperatorTenantUsage | None = None
    error: OperatorTenantReadError | None = None


class OperatorTenantFanoutResponse(BaseModel):
    items: list[OperatorTenantRead] = Field(default_factory=list)
    total: int = Field(ge=0)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)


class OperatorOrganizationRecentSession(BaseModel):
    id: UUID
    status: str
    review_status: Literal[
        "awaiting_review", "in_review", "review_complete"
    ]
    last_scored_at: datetime | None = None
    created_at: datetime
    score_status: str | None = None


class OperatorOrganizationActivity(BaseModel):
    active_cases: int = Field(ge=0)
    awaiting_review: int = Field(ge=0)
    in_flight_jobs: int = Field(ge=0)
    scored_session_count: int = Field(ge=0)
    recent_sessions: list[OperatorOrganizationRecentSession] = Field(
        default_factory=list
    )


class OperatorOrganizationActivityRead(BaseModel):
    organization_id: str
    status: Literal["available", "unavailable", "error"]
    activity: OperatorOrganizationActivity | None = None
    error: OperatorTenantReadError | None = None


class OperatorSpendMetric(BaseModel):
    spend_usd: Decimal = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    calls: int = Field(ge=0)
    unpriced_calls: int = Field(ge=0)

    @field_serializer("spend_usd")
    def serialize_spend_usd(self, value: Decimal) -> str:
        return format(value, ".10f")


class OperatorSpendTotal(OperatorSpendMetric):
    missing_attribution_rejections: int = Field(default=0, ge=0)


class OperatorSpendByCategory(OperatorSpendMetric):
    category: str


class OperatorSpendByModel(OperatorSpendMetric):
    model_id: str | None


class OperatorSpendByOrganization(BaseModel):
    organization_id: str
    slug: str
    name: str
    status: Literal["available", "error"]
    metric: OperatorSpendMetric | None = None
    error: OperatorTenantReadError | None = None


class OperatorSpendDaily(BaseModel):
    date: date
    total: OperatorSpendMetric
    by_category: dict[str, OperatorSpendMetric]


class OperatorSpendPeriod(BaseModel):
    days: Literal[7, 30, 90]
    from_date: date
    to_date: date
    timezone: Literal["America/New_York"] = "America/New_York"


class OperatorSpendResponse(BaseModel):
    period: OperatorSpendPeriod
    pricing_basis: Literal["list_price_estimate"] = "list_price_estimate"
    categories: list[str]
    total: OperatorSpendTotal
    by_category: list[OperatorSpendByCategory]
    by_model: list[OperatorSpendByModel]
    by_organization: list[OperatorSpendByOrganization]
    daily: list[OperatorSpendDaily]


ReleaseGateSnapshotStatus = Literal["passed", "missing", "invalid", "stale", "failed"]


class ReleaseGateSnapshotUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ReleaseGateSnapshotStatus
    detail: str
    generated_at: datetime | None = None
    manifest_path: str | None = None
    manifest_schema: str | None = None
    max_age_hours: float = Field(default=48.0, gt=0)
    git_sha: str | None = None
    run_id: str | None = None
    task_family_id: str | None = None
    session_count: int = Field(default=0, ge=0)
    source: str = "manifest"
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReleaseGateSnapshot(BaseModel):
    id: UUID
    tenant_id: str = organization_id_field()
    gate_id: str
    status: ReleaseGateSnapshotStatus
    detail: str
    generated_at: datetime | None = None
    age_hours: float | None = None
    manifest_path: str | None = None
    manifest_schema: str | None = None
    max_age_hours: float = 48.0
    git_sha: str | None = None
    run_id: str | None = None
    task_family_id: str | None = None
    session_count: int = 0
    source: str = "manifest"
    metadata: dict[str, Any] = Field(default_factory=dict)
    updated_by_user_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
