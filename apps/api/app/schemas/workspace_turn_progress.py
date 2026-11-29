"""Assistant turn progress in the candidate workspace conversation (L530)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field


class CandidateWorkspaceTurnModelStep(BaseModel):
    kind: Literal["model"]
    heading: str | None
    started_at: datetime
    ended_at: datetime | None


class CandidateWorkspaceTurnToolStep(BaseModel):
    kind: Literal["tool"]
    label: str
    started_at: datetime
    ended_at: datetime | None


CandidateWorkspaceTurnStep = Annotated[
    CandidateWorkspaceTurnModelStep | CandidateWorkspaceTurnToolStep,
    Field(discriminator="kind"),
]


class CandidateWorkspaceTurnProgress(BaseModel):
    steps: list[CandidateWorkspaceTurnStep]


class CandidateWorkspaceConversationAssistantTurnItem(BaseModel):
    kind: Literal["assistant_turn"]
    stream_position: int = Field(ge=1)
    assistant_turn_id: str
    request_message_id: str
    started_at: datetime
    ended_at: datetime
    outcome: Literal["completed", "stopped", "failed"]
    steps: list[CandidateWorkspaceTurnStep]
