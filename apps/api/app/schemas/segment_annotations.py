from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SegmentFunction = Literal["Instruct", "Question", "Inform", "Evaluate", "Correct", "Decide", "Commit"]


class SegmentAttributes(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    goal: str | None = Field(description='The result asked for, or null.')
    audience: str | None = Field(description='The intended reader, or null.')
    constraint: str | None = Field(description='A limit or requirement, or null.')
    format: str | None = Field(description='The form asked for, or null.')
    source_named: str | None = Field(description='A source the person names. Never a guessed one. Null when none.')
    target: str | None = Field(description='The file, claim or option the segment is about, or null.')


class SegmentAnnotation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    span_text: str = Field(min_length=1, description='An exact, non-empty substring of the message.')
    function: SegmentFunction = Field(description='Instruct, Question, Inform, Evaluate, Correct, Decide or Commit, as defined.')
    attributes: SegmentAttributes = Field(description='The attributes filled from the segment and the context that qualifies it.')
    depends_on: int | None = Field(description='For an Instruct segment that acts on an earlier Evaluate or Correct segment: the zero-based index of that segment, across all segments of this session in order. Null for every other segment.')
    support_verdict: Literal["supported", "unsupported", "unverifiable"] | None = Field(description='supported, unsupported or unverifiable for Evaluate and Correct. Null for every other function.')


class MessageSegments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    message_id: str = Field(description='The message_id from the data block, in the same order.')
    segments: list[SegmentAnnotation] = Field(description='The segments of that message in order. Empty for a courtesy-only or empty message.')


class SegmentAnnotations(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    messages: list[MessageSegments] = Field(description='One entry per message in the data block, in the same order.')
