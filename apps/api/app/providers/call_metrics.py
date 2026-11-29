"""Observed call metrics, separate from request construction, response bodies and pricing."""

from typing import Any, TypedDict

from app.providers.response_fields import usage_field


class CallMetrics(TypedDict):
    first_chunk_ms: int | None
    first_output_ms: int | None
    cached_tokens: int | None
    reasoning_tokens: int | None


class CallLogMetrics(CallMetrics):
    reported_reasoning_tokens: int | None


def call_metrics(response: Any, state: Any) -> CallMetrics:
    # Stream reconstruction can synthesize reasoning_tokens=0. Observe the upstream usage instead.
    reported = response if state is None else {"usage": state.reported_usage}
    reasoning = usage_field(reported, "reasoning_tokens", details="completion_tokens_details")
    if reasoning is None:
        reasoning = usage_field(reported, "reasoning_tokens")
    return {
        "first_chunk_ms": state.first_chunk_ms if state is not None else None,
        "first_output_ms": state.first_output_ms if state is not None else None,
        "cached_tokens": usage_field(reported, "cached_tokens", details="prompt_tokens_details"),
        "reasoning_tokens": reasoning,
    }


def call_log_metrics(response: Any, metrics: CallMetrics) -> CallLogMetrics:
    return {
        **metrics,
        "reported_reasoning_tokens": metrics["reasoning_tokens"],
        "reasoning_tokens": usage_field(response, "reasoning_tokens", details="completion_tokens_details"),
    }
