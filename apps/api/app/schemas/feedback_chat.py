from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FeedbackChatAvailability(BaseModel):
    available: bool
    opened: bool


class FeedbackChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=8000)

    @field_validator("text")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("feedback_chat_message_empty")
        return value


class FeedbackQuotedSpan(BaseModel):
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class FeedbackChatMessage(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    role: Literal["candidate", "assistant"]
    text: str | None
    created_at: datetime
    status: Literal["pending", "delivered", "failed"]
    quoted_spans: list[FeedbackQuotedSpan] = Field(default_factory=list)


class FeedbackChatState(FeedbackChatAvailability):
    messages: list[FeedbackChatMessage]
    suggestion_chips: list[str]
    candidate_message_count: int = Field(ge=0)
    candidate_message_limit: int = Field(gt=0)


class FeedbackChatExchange(BaseModel):
    message: FeedbackChatMessage
    reply: FeedbackChatMessage
