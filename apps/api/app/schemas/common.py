from __future__ import annotations

from typing import Any

from pydantic import (
    AliasChoices,
    BaseModel,
    Field,
)


def organization_id_field() -> Any:
    return Field(
        ...,
        serialization_alias="organization_id",
        validation_alias=AliasChoices("organization_id", "tenant_id"),
    )


class MetricSpec(BaseModel):
    key: str
    description: str
    formula: str
    source_events: list[str] = Field(default_factory=list)


class ErrorResponse(BaseModel):
    code: str | None = None
    detail: str
    error_code: str | None = None
    error_detail: str | None = None
    request_id: str | None = None


class MetaVersion(BaseModel):
    production: bool
    api_version: str
    schema_version: str
    git_sha: str | None = None
    release_tag: str | None = None


class ModelOptionStatus(BaseModel):
    model: str
    available: bool
    resolved_model: str | None = None


class ModelOptionsResponse(BaseModel):
    model_provider: str
    required_models: list[str] = Field(default_factory=list)
    defaults_by_agent: dict[str, str] = Field(default_factory=dict)
    options: list[ModelOptionStatus] = Field(default_factory=list)
