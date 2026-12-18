from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.assessments import TryoutKey
from app.schemas.run_arms import ConditionAssignment, FeedbackCondition


class ScenarioRegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=120)
    availability: Literal["all", "restricted"]
    organization_id: str | None = None

    @model_validator(mode="after")
    def availability_target(self):
        if (self.availability == "restricted") != (self.organization_id is not None):
            raise ValueError("Restricted availability requires exactly one organization")
        return self


class ScenarioTask(BaseModel):
    key: str
    name: str
    time_limit_minutes: int | None
    dimensions: list[str]
    label_only_dimensions: list[str]


class ScenarioOrganization(BaseModel):
    slug: str
    organization_id: str
    name: str
    links_issued: int


class ScenarioRead(BaseModel):
    id: str
    slug: str | None
    name: str
    # "retired": a published family whose library lifecycle is archived.
    status: Literal["published", "draft", "retired"]
    availability: Literal["all", "restricted"] | None
    organization_id: str | None
    organization_name: str | None = None
    organization_slug: str | None = None
    registered: bool
    already_assigned: bool = False
    task_count: int
    time_limits_minutes: list[int | None]
    total_minutes: int | None
    tasks: list[ScenarioTask]
    organizations: list[ScenarioOrganization]


class ScenarioListResponse(BaseModel):
    items: list[ScenarioRead]


class ScenarioAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario_id: UUID
    mode: Literal['pinned', 'follow_latest'] = 'pinned'
    # The run's arm, fixed once created; the same vocabulary as AssessmentRunPolicy.
    condition_assignment: ConditionAssignment = "fixed"
    feedback_condition: FeedbackCondition | None = None

    @model_validator(mode="after")
    def arm_matches_assignment(self):
        if self.condition_assignment == "randomized" and self.feedback_condition is not None:
            raise ValueError("A randomized assignment takes no feedback condition")
        if self.condition_assignment == "fixed" and self.feedback_condition is None:
            self.feedback_condition = "ai_feedback"
        return self


class AssignedScenario(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    scenario_id: str
    scenario_slug: str
    scenario_name: str
    source_version: int
    mode: Literal['pinned', 'follow_latest']
    task_family_id: str
    run_id: str
    task_count: int
    total_minutes: int | None
    assigned_by: str
    assigned_at: datetime
    removed_at: datetime | None
    links_issued: int = 0
    # Read from the run policy: the arm is fixed once links can be issued.
    condition_assignment: ConditionAssignment = "fixed"
    # Null for a randomized run, where each participant draws an arm at launch.
    feedback_condition: FeedbackCondition | None = None


class AssignedScenarioListResponse(BaseModel):
    items: list[AssignedScenario]


class ScenarioAdoptRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    task_family_id: UUID
    run_id: UUID
    dry_run: bool = False


class ScenarioAdoptResponse(BaseModel):
    scenario_id: str
    task_family_id: str
    run_id: str
    dry_run: bool
    differing_paths: list[str]
    assignment: AssignedScenario | None = None


class TryoutSetRequest(BaseModel):
    key: TryoutKey = "recovery-day"
    model_config = ConfigDict(extra='forbid')
    scenario_id: UUID
    feedback_condition: FeedbackCondition = 'ai_feedback_chat'
    dry_run: bool = False


class ScenarioAssignmentPlan(BaseModel):
    scenario_id: str
    scenario_slug: str
    source_version: int
    run_id: str | None
    mode: Literal['pinned', 'follow_latest']


class TryoutResponse(ScenarioAssignmentPlan):
    key: TryoutKey
    organization_id: str
    organization_slug: str
    condition_assignment: ConditionAssignment
    feedback_condition: FeedbackCondition | None
    dry_run: bool


class EmployeeUploadBatch(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    scenario_id: str
    scenario_name: str
    run_id: str
    file_name: str
    uploaded_by: str
    created_at: datetime
    links_issued: int
    skipped_duplicate_count: int
    skipped_other_domain_count: int


class EmployeeUploadListResponse(BaseModel):
    items: list[EmployeeUploadBatch]
