from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ScoreSwitchReverse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_ids: list[UUID] = Field(min_length=1)


class ScoreSwitchPromote(ScoreSwitchReverse):
    version_label: str
    family_ids: list[str] = Field(min_length=1)


class ScoreSwitchResponse(BaseModel):
    dry_run: bool
    count: int
    session_ids: list[UUID]
