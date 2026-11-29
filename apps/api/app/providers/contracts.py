from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Literal, Protocol

from app.providers.llm_call_context import LLMCallContext


# Long reasoning can exceed the default timeout; a timed-out attempt restarts from zero.
LONG_REASONING_TIMEOUT_SECONDS = 480.0


@dataclass(frozen=True)
class QuickRetryPolicy:
    max_attempts: int = 2
    remaining_seconds: Callable[[], float] | None = None


@dataclass(frozen=True)
class ProviderOutput:
    content: str
    model: str
    provider: str
    latency_ms: int
    finish_reason: str | None = None
    model_served: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cost_usd: Decimal | None = None
    cost_source: str | None = None
    priced_model_id: str | None = None
    pricing_catalog_version: str | None = None
    gateway_call_id: str | None = None
    upstream_response_id: str | None = None
    gateway_duration_ms: int | None = None
    gateway_overhead_ms: int | None = None
    gateway_attempted_retries: int | None = None
    gateway_attempted_fallbacks: int | None = None
    upstream_model: str | None = None
    attempts: int = 1


@dataclass(frozen=True)
class AssistantTurnTextProviderOutput:
    kind: Literal["assistant_message"]
    content: str
    model: str
    provider: str
    latency_ms: int
    finish_reason: str | None = None
    model_served: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cost_usd: Decimal | None = None
    cost_source: str | None = None
    priced_model_id: str | None = None
    pricing_catalog_version: str | None = None


@dataclass(frozen=True)
class AssistantTurnToolCallProviderOutput:
    kind: Literal["tool_call"]
    tool_name: str
    arguments: dict[str, Any]
    tool_call_id: str
    model: str
    provider: str
    latency_ms: int
    text: str | None = None
    finish_reason: str | None = None
    model_served: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cost_usd: Decimal | None = None
    cost_source: str | None = None
    priced_model_id: str | None = None
    pricing_catalog_version: str | None = None


AssistantTurnProviderOutput = (
    AssistantTurnTextProviderOutput | AssistantTurnToolCallProviderOutput
)


@dataclass(frozen=True)
class AssistantToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class AssistantToolExchange:
    tool_call_id: str
    tool_name: str
    arguments: dict[str, Any]
    output: dict[str, Any]


class ProgressSink(Protocol):
    """Receives one workspace-turn call's streamed reasoning text (L530)."""

    def on_reasoning_delta(self, text: str) -> None: ...

    def heading(self) -> str | None: ...


class CoDesignProvider(Protocol):
    def generate_variant(self, prompt: str, *, context: LLMCallContext | None = None) -> ProviderOutput: ...

    def generate_rubric(self, prompt: str, *, context: LLMCallContext | None = None) -> ProviderOutput: ...


class AssistantProvider(Protocol):
    model: str

    def contextual_hint(self, prompt: str, *, context: LLMCallContext | None = None) -> ProviderOutput: ...

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        *,
        audio_format: str,
        context: LLMCallContext,
    ) -> ProviderOutput: ...

    def workspace_turn(
        self,
        prompt: str,
        *,
        tools: tuple[AssistantToolDefinition, ...] = (),
        tool_history: tuple[AssistantToolExchange, ...] = (),
        continuation_from: str | None = None,
        system_message: str | None = None,
        context: LLMCallContext | None = None,
        retry_policy: QuickRetryPolicy | None = None,
        progress: ProgressSink | None = None,
    ) -> AssistantTurnProviderOutput: ...


class EvaluatorProvider(Protocol):
    def evaluate_structured(self, prompt: str, *, response_schema: dict[str, Any], context: LLMCallContext,
                            reasoning_effort: str | None = None, system_message: str | None = None,
                            request_timeout_seconds: float | None = None,
                            max_retries: int | None = None, num_retries: int | None = None,
                            retry_policy: QuickRetryPolicy | None = None) -> ProviderOutput:
        raise RuntimeError("provider_structured_evaluation_unsupported")

    def annotate_segments(self, prompt: str, *, context: LLMCallContext | None = None,
                          request_timeout_seconds: float | None = None,
                          max_retries: int | None = None, num_retries: int | None = None) -> ProviderOutput: ...


SEGMENT_REASONING_EFFORT = "medium"
