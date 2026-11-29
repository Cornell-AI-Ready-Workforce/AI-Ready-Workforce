"""Operator scenario bundles: the submitted source of a library scenario."""
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from app.schemas.scenarios import ScenarioRegistrationRequest
from app.schemas.scoring_units import ScoringUnit


class ScenarioBundleMaterial(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    # Path under the attempt folder in POSIX form; the builder checks it. Bundle only: runtime packs keep no file.
    file: str
    title: str = Field(min_length=1)
    content: str
    metadata: dict[str, Any]


class ScenarioBundle(BaseModel):
    """The manifest mapping, the publish settings (null for a draft), materials by attempt key, and the scoring unit."""
    model_config = ConfigDict(extra="forbid")
    manifest: dict[str, Any]
    publish: dict[str, Any] | None
    materials: dict[str, list[ScenarioBundleMaterial]]
    scoring: ScoringUnit | None = None

    @model_validator(mode="after")
    def _scoring_folder_free(self):
        # The aiw_ops folder keeps the unit in scoring/ (aiw_ops_lib/scoring_folder.py, which repeats this rule; the
        # API cannot import the CLI). A layout name equal to it in any letter case would collide on a macOS disk.
        names = [self.manifest.get(key) for key in ("materials_dir", "publish_template")]
        if self.scoring is not None and any(isinstance(name, str) and name.casefold() == "scoring" for name in names):
            raise ValueError("manifest materials_dir and publish_template must not be scoring, in any letter case, "
                             "in a bundle with a scoring unit.")
        return self

    # No return annotation: pydantic then keeps the model schema in OpenAPI.
    @model_serializer(mode="wrap")
    def _omit_absent_scoring(self, handler: SerializerFunctionWrapHandler):
        # A bundle without a unit keeps its canonical form, so stored digests and import fingerprints stay valid.
        data = handler(self)
        if data.get("scoring") is None:
            data.pop("scoring", None)
        return data


class ScenarioBundleImportRequest(ScenarioRegistrationRequest):
    bundle: ScenarioBundle
    # Runs every import check and the build; creates no scenario, revision, idempotency record or success audit row.
    # The import fingerprint leaves it out.
    dry_run: bool = False


class ScenarioBundleImportResponse(BaseModel):
    # Null for a dry run that would create a scenario; a dry run that replays an earlier import names its scenario.
    scenario_id: str | None
    slug: str
    status: Literal["published", "draft"]
    version: int
    digest: str
    dry_run: bool


class ScenarioBundlePushRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    bundle: ScenarioBundle
    dry_run: bool = False


class ScenarioBundleRevertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    expected_version: int = Field(ge=1)
    dry_run: bool = False


class ScenarioBundleChange(BaseModel):
    section: Literal["manifest", "publish", "materials", "scoring"]
    path: str
    change: Literal["added", "removed", "changed", "reordered"]


class ScenarioFollowLatestChange(BaseModel):
    organization_id: str
    organization_slug: str
    assignment_id: str
    run_id: str
    from_version: int
    to_version: int


class ScenarioFollowLatestSkipped(ScenarioFollowLatestChange):
    reason: Literal['organization_not_shared'] = 'organization_not_shared'
    isolation_tier: str | None


class ScenarioBundlePushResponse(BaseModel):
    scenario_id: str
    applied: bool
    unchanged: bool
    dry_run: bool
    from_version: int
    version: int
    digest: str
    status: Literal["published", "draft"]
    diff: list[ScenarioBundleChange]
    follow_latest: list[ScenarioFollowLatestChange] = Field(default_factory=list)
    follow_latest_skipped: list[ScenarioFollowLatestSkipped] = Field(default_factory=list)


class ScenarioRevisionRead(BaseModel):
    version: int
    digest: str
    actor_subject: str
    created_at: datetime
    reverted_from_version: int | None


class ScenarioRevisionListResponse(BaseModel):
    items: list[ScenarioRevisionRead]


class ScenarioBundleExport(ScenarioRevisionRead):
    scenario_id: str
    bundle: ScenarioBundle
