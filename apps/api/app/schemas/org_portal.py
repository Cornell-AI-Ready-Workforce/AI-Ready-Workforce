from datetime import date, datetime
import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, field_validator, model_validator

from app.schemas.identity import AuthTokenResponse, CurrentUserSession

PortalFeature = Literal[
    "dashboard",
    "team",
    "demo",
    "cases",
    "generator",
    "assessments",
    "cohorts",
    "candidates",
    "reports",
    "review_queue",
    "calibration",
    "submissions",
    "governance",
    "ops",
]
PORTAL_FEATURES = list(PortalFeature.__args__)
RESERVED_SLUGS = {"scenario-library","app", "api", "rf", "www", "mail", "ops", "operator"}
OrgStaffRole = Literal["org_admin", "org_staff"]
OrganizationStatus = Literal["active", "suspended", "archived"]
EMPLOYEE_EMAIL = re.compile(r'[^\s@\x00-\x1f\x7f]+@[^\s@\x00-\x1f\x7f]+\.[^\s@\x00-\x1f\x7f]+')


class EmployeeResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    dry_run: bool = Field(strict=True)
    reason: Literal["link_expired", "could_not_start", "other"] | None = None

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        value = value.strip().lower()
        if len(value) > 255 or not EMPLOYEE_EMAIL.fullmatch(value):
            raise ValueError("invalid_email")
        return value


class EmployeeResetResponse(BaseModel):
    dry_run: bool
    expires_at: datetime


def _email_domain(value: str) -> str:
    value = value.lower()
    if "." not in value or any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in value.split(".")
    ):
        raise ValueError("Invalid email domain")
    return value


class OrgEntryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    study_entry_run_id: UUID | None
    open_entry_run_id: UUID | None
    study_completion_redirect_url: HttpUrl | None
    study_completion_code: str | None = Field(min_length=1, max_length=255)


class OrgPublicResponse(BaseModel):
    slug: str
    name: str
    allowed_email_domain: str | None
    staff_auth_mode: Literal["sso", "password"]


class OrgCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=255)
    slug: str = Field(min_length=1, max_length=32)
    allowed_email_domain: str = Field(min_length=3, max_length=253)

    @field_validator("slug")
    @classmethod
    def slug_valid(cls, value: str) -> str:
        value = value.lower()
        if value in RESERVED_SLUGS or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", value):
            raise ValueError("Invalid organization slug")
        return value

    @field_validator("allowed_email_domain")
    @classmethod
    def domain_valid(cls, value: str) -> str:
        return _email_domain(value)


class OrgCreateResponse(OrgPublicResponse):
    organization_id: str
    created_at: datetime
    portal_features: list[PortalFeature]


class OrgUpdateRequest(BaseModel):
    """Partial update: an omitted field keeps its value; none can be cleared. The slug never changes."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    allowed_email_domain: str | None = Field(default=None, min_length=3, max_length=253)
    status: OrganizationStatus | None = None

    @field_validator("allowed_email_domain")
    @classmethod
    def domain_valid(cls, value: str | None) -> str | None:
        return None if value is None else _email_domain(value)

    @model_validator(mode="after")
    def set_fields_have_values(self):
        if not self.model_fields_set or any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Provide at least one field, and no null values")
        return self


class OrgUpdateResponse(OrgPublicResponse):
    organization_id: str
    status: OrganizationStatus


class OrgStaffMember(BaseModel):
    membership_id: str
    email: str
    role: OrgStaffRole
    status: Literal["active", "pending", "expired", "disabled"]
    last_signed_in_at: datetime | None


class OrgStaffListResponse(BaseModel):
    items: list[OrgStaffMember]


class OrgStaffCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=255)
    role: OrgStaffRole

    @field_validator("email")
    @classmethod
    def email_valid(cls, value: str) -> str:
        value = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Invalid email")
        return value


class StaffSetupLinkResponse(BaseModel):
    membership_id: str
    email: str
    setup_url: str
    expires_at: datetime


class OrgStaffCreateResponse(StaffSetupLinkResponse):
    pass


class StaffSetupInspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=256)


class StaffSetupCompleteRequest(StaffSetupInspectRequest):
    password: SecretStr = Field(min_length=15, max_length=1024)
    password_confirmation: SecretStr = Field(min_length=15, max_length=1024)

    @model_validator(mode="after")
    def matching_passwords(self):
        if self.password.get_secret_value() != self.password_confirmation.get_secret_value():
            raise ValueError("Passwords do not match")
        return self


class StaffSetupContext(BaseModel):
    organization: OrgPublicResponse
    email: str
    expires_at: datetime


class EmployeeLinkInspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=256)


class EmployeeLinkContext(BaseModel):
    org_portal_url: str
    organization: OrgPublicResponse
    expires_at: datetime


class StaffSignInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=255)
    password: SecretStr = Field(min_length=1, max_length=1024)


class StaffAuthResponse(AuthTokenResponse):
    session: CurrentUserSession


class OperatorOrgView(BaseModel):
    organization_id: str
    organization: OrgPublicResponse
    actor_type: Literal["operator"] = "operator"
    read_only: Literal[True] = True
    portal_features: list[PortalFeature]


DisclosureStatus = Literal["visible", "suppressed", "empty", "unavailable", "mixed_scenarios"]
DimensionKey = Literal["delegation", "description", "discernment", "diligence", "adaptive_flexibility"]


class OrgDashboardTaskStatistic(BaseModel):
    eligible_count: int
    mean: float | None = None
    share_at_4_plus: float | None = None
    disclosure_status: DisclosureStatus


class OrgDashboardChangeStatistic(BaseModel):
    eligible_count: int
    mean: float | None = None
    disclosure_status: DisclosureStatus


class OrgDashboardTaskScores(BaseModel):
    scenario_names: list[str] = Field(default_factory=list)
    task_1: OrgDashboardTaskStatistic
    task_2: OrgDashboardTaskStatistic


class OrgDashboardScore(OrgDashboardTaskScores):
    change: OrgDashboardChangeStatistic


class OrgDashboardDimension(OrgDashboardScore):
    key: DimensionKey


class OrgDashboardPeopleScored(BaseModel):
    task_1: int
    task_2: int
    both: int


class OrgDashboardTime(BaseModel):
    eligible_count: int
    median: float | None = None
    mean: float | None = None
    p25: float | None = None
    p75: float | None = None
    disclosure_status: DisclosureStatus


class OrgDashboardWindow(BaseModel):
    range_days: Literal[7, 30, 90]
    start_date: date
    end_date: date
    as_of: datetime
    timezone: Literal["UTC"] = "UTC"


class OrgDashboardDaily(BaseModel):
    date: date
    entered: int
    completed: int


class OrgDashboardGroup(BaseModel):
    id: str
    label: str


class OrgDashboardSplit(OrgDashboardGroup):
    completed: int
    invited: int
    share: float | None


class OrgDashboardTotals(BaseModel):
    invited: int
    entered: int
    entered_all_time: int
    completed_all_time: int
    entry_rate: float | None
    completion_rate: float | None
    batch_count: int


class OrgDashboardWeek(BaseModel):
    start_date: date
    end_date: date
    entered: int
    completed: int
    score: OrgDashboardScore
    time: OrgDashboardTime


class OrgDashboardStatus(BaseModel):
    not_started: int
    in_progress: int
    completed: int
    links_issued: int


class OrgDashboardResponse(BaseModel):
    window: OrgDashboardWindow
    group: str
    scenario_task_count: Literal[1, 2] | None = None
    groups: list[OrgDashboardGroup]
    hero_completed: int
    # Sessions of the window's completions whose score is retired: left out of every score number (L541).
    retired_score_excluded_count: int = Field(ge=0)
    split: list[OrgDashboardSplit]
    daily: list[OrgDashboardDaily]
    totals: OrgDashboardTotals
    time: OrgDashboardTime
    score: OrgDashboardScore
    dimensions: list[OrgDashboardDimension]
    people_scored: OrgDashboardPeopleScored
    weeks: list[OrgDashboardWeek]
    status: OrgDashboardStatus
