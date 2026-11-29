from __future__ import annotations

from datetime import datetime, timezone

from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
)
from app.schemas.common import organization_id_field

# Password-minted operator tokens live at most 24 hours; longer access uses an operator API key.
PLATFORM_OPERATOR_TOKEN_MAX_TTL_SECONDS = 86_400


class OrganizationRecord(BaseModel):
    organization_id: str
    slug: str
    name: str
    kind: str = "customer"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TeamMember(BaseModel):
    membership_id: str
    organization_id: str
    org_slug: str
    user_id: str
    email: str
    display_name: str
    role: str
    is_active: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TeamMemberListResponse(BaseModel):
    items: list[TeamMember] = Field(default_factory=list)


class TeamMemberUpdateRequest(BaseModel):
    role: str | None = None
    is_active: bool | None = None


class PendingInvite(BaseModel):
    invite_id: str
    organization_id: str
    org_slug: str
    email: str
    role: str
    status: str = "pending"
    invited_by_user_id: str | None = None
    accepted_by_user_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None
    expires_at: datetime


class TeamInviteCreateResponse(PendingInvite):
    invite_token: str


class PendingInviteListResponse(BaseModel):
    items: list[PendingInvite] = Field(default_factory=list)


class TeamInviteCreateRequest(BaseModel):
    email: str
    role: str


class TeamInviteAcceptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    invite_token: str = Field(min_length=1, max_length=256)
    display_name: str = Field(min_length=1, max_length=255)


class TeamInviteAcceptResponse(BaseModel):
    org_slug: str
    organization_name: str
    display_name: str


class CurrentUserSession(BaseModel):
    user_id: str
    email: str
    display_name: str
    organization_id: str
    org_slug: str
    organization_name: str
    role: str
    session_mode: str
    portal_features: list[str] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)


class DevBootstrapOrgRequest(BaseModel):
    name: str
    slug: str
    admin_email: str
    hiring_manager_email: str
    hiring_specialist_email: str


class DevBootstrapOrgResponse(BaseModel):
    organization: OrganizationRecord
    members: list[TeamMember] = Field(default_factory=list)


class DevOrganizationSummary(BaseModel):
    organization: OrganizationRecord
    members: list[TeamMember] = Field(default_factory=list)


class DevOrganizationListResponse(BaseModel):
    items: list[DevOrganizationSummary] = Field(default_factory=list)


class DevOrganizationCleanupRequest(BaseModel):
    dry_run: bool = True


class DevOrganizationCleanupResponse(BaseModel):
    dry_run: bool
    seeded_demo_org: bool
    removed_slugs: list[str] = Field(default_factory=list)
    removed_tenant_ids: list[str] = Field(default_factory=list)
    kept_slugs: list[str] = Field(default_factory=list)
    removed_user_ids: list[str] = Field(default_factory=list)


class DevLoginAsRequest(BaseModel):
    org_slug: str
    user_id: str


class DevLoginAsResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    kid: str
    session: CurrentUserSession


class AuthTokenRequest(BaseModel):
    role: str
    user_id: str
    tenant_id: str = organization_id_field()
    expires_in_seconds: int | None = None


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    kid: str


class PlatformOperatorTokenRequest(BaseModel):
    email: str = Field(min_length=1, max_length=255)
    password: SecretStr
    expires_in_seconds: int | None = Field(default=None, ge=1, le=PLATFORM_OPERATOR_TOKEN_MAX_TTL_SECONDS)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class OperatorApiKeyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class OperatorApiKeyRead(BaseModel):
    id: str
    label: str
    subject: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    revoked_by: str | None


class OperatorApiKeyCreated(OperatorApiKeyRead):
    key: str = Field(description="Shown once; the server stores only its SHA-256 digest.")


class OperatorApiKeyListResponse(BaseModel):
    items: list[OperatorApiKeyRead]
