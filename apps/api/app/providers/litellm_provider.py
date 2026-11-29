from __future__ import annotations

from app.schemas.segment_annotations import SegmentAnnotations

import base64
import json
import logging
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from email.utils import format_datetime, parsedate_to_datetime
from functools import partial
from importlib.metadata import version as package_version
from typing import Any, Callable, Literal, override
from uuid import uuid4

from app.core.config import get_settings
from app.core.telemetry import operation
from app.providers.contracts import (
    AssistantProvider,
    AssistantToolDefinition,
    AssistantToolExchange,
    AssistantTurnProviderOutput,
    AssistantTurnTextProviderOutput,
    AssistantTurnToolCallProviderOutput,
    CoDesignProvider,
    EvaluatorProvider,
    ProgressSink,
    ProviderOutput,
    QuickRetryPolicy,
)
from app.providers.llm_call_context import (
    JobOwnershipLost, JobRuntimeExceeded, LLMAccountingContext, LLMCallContext,
    current_job_ownership_lost, current_job_deadline, current_llm_call_attempt, current_llm_progress,
)
from app.providers.model_catalog import (
    MODEL_CAPABILITIES,
    MODEL_ID_ALIASES,
    SUPPORTED_MODEL_IDS,
    default_model_for_agent,
    get_model_catalog_snapshot,
)
from app.providers.request_fingerprint import compute_request_fingerprint, normalize_request_params
from app.providers.output_budget import output_limit
from app.providers.litellm_stream import StreamState, stream_completion
from app.providers.call_metrics import call_log_metrics, call_metrics
from app.providers.response_fields import (
    field,
    mapping as _mapping,
    response_finish_reason,
    response_model_id as _response_model_id,
    usage_field,
)
from app.providers.litellm_response_body import _raw_response_body_text
from app.providers.workspace_turn_messages import _workspace_messages, _workspace_tool_wire
from app.core.analytics_events import emit_ai_call_completed


_llm_logger = logging.getLogger("aiw.llm")

AgentType = Literal["codesign", "assistant", "evaluator"]
ReasoningEffort = Literal["low", "medium", "high", "xhigh"]
CostSource = Literal["provider_reported", "litellm_calculated", "unpriced"]

_ALLOWED_REASONING: set[str] = {"low", "medium", "high", "xhigh"}
LITELLM_PRICING_CATALOG_VERSION = f"litellm-{package_version('litellm')}"
# L280: fixed standard rates override LiteLLM's temporary promotional pricing.
# https://ai.google.dev/gemini-api/docs/pricing (owner verified 2026-10-15).
MODEL_LIST_PRICES: dict[str, dict[str, Any]] = {
    "gemini/gemini-4-argon": {
        "input_cost_per_token": 0.000004,
        "output_cost_per_token": 0.000020,
        "cache_read_input_token_cost": 0.0000002,
        "litellm_provider": "gemini",
        "mode": "chat",
    },
    # https://aistudio.google.com/docs/pricing#gemini-4-hydrogen (verified 2026-11-19).
    "gemini/gemini-4-hydrogen": {
        "input_cost_per_token": 0.0000015,
        "output_cost_per_token": 0.0000075,
        "cache_read_input_token_cost": 0.000000075,
        "litellm_provider": "gemini",
        "mode": "chat",
    },
}
AUDIO_TRANSCRIPTION_INSTRUCTION = (
    "Transcribe this audio verbatim. Output only the transcript text."
)


def _strict_json_schema_response_format(name: str, schema: dict[str, Any]) -> dict[str, Any]:
    """OpenAI-style strict structured-output request for an evaluator call.

    The LiteLLM proxy is OpenAI-compatible (``custom_llm_provider='openai'``) and
    translates this to the served model's native structured-output contract
    (e.g. Gemini ``responseSchema``). The scoring-side parser stays as the
    safety net; a matching strict schema makes malformed shapes impossible.
    """
    return {
        "type": "json_schema",
        "json_schema": {"name": name, "strict": True, "schema": schema},
    }


_GROUNDING_CLAIMS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim": {"type": "string"},
                    "rationale": {"type": "string"},
                    "classification": {
                        "type": "string",
                        "enum": [
                            "supported_by_context",
                            "planted_protocol_content",
                            "fabricated",
                        ],
                    },
                },
                "required": ["claim", "rationale", "classification"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["claims"],
    "additionalProperties": False,
}
_GROUNDING_CLAIMS_RESPONSE_FORMAT = _strict_json_schema_response_format(
    "grounding_claims", _GROUNDING_CLAIMS_SCHEMA
)


@dataclass(frozen=True)
class LLMCostEstimate:
    cost_usd: Decimal | None
    cost_source: CostSource
    priced_model_id: str | None
    pricing_catalog_version: str | None


@dataclass
class _CompletionContext:
    context: LLMAccountingContext | None
    model: str
    trace_id: str
    attempts: int = 1
    call_id: str | None = None
    retry_policy: QuickRetryPolicy | None = None
    progress: ProgressSink | None = None
    stream_state: StreamState | None = None


_current_completion_context: ContextVar[_CompletionContext | None] = ContextVar("completion_context", default=None)


class ProviderHedgeWinnerChosen(RuntimeError):
    """The other validated hedge branch won before a provider attempt."""


def _default_completion_fn(**kwargs):
    try:
        from litellm import APIConnectionError, Timeout, acompletion, completion
    except ImportError as exc:
        raise RuntimeError("provider_litellm_sdk_missing") from exc

    from app.providers.transport_errors import CONNECTION_FAILURES, TIMEOUTS
    from litellm import ContentPolicyViolationError
    from tenacity import Retrying, retry_if_exception, stop_after_attempt, stop_when_event_set, wait_exponential, wait_random

    accounting = current_llm_call_attempt.get()
    call_context = _current_completion_context.get() or _CompletionContext(
        context=None, model=kwargs["model"], trace_id=accounting.trace_id if accounting is not None else str(uuid4()))
    policy = call_context.retry_policy
    normal_timeout = kwargs["timeout"]
    attempt_started = time.monotonic()
    stream_state = StreamState()

    def attempt_seconds():
        return max(0.0, time.monotonic() - attempt_started)

    def retryable(exc):
        status_code = getattr(exc, "status_code", None)
        if stream_state.received:
            return False
        if policy is not None:
            if attempt_seconds() >= 60.0:
                return False
            if isinstance(exc, Timeout) and status_code == 504:
                return True
            if isinstance(status_code, int) and 400 <= status_code < 500 and status_code != 429:
                return False
            connection_error = False
            cause = exc
            while cause is not None:
                if isinstance(cause, (*TIMEOUTS, ContentPolicyViolationError)):
                    return False
                connection_error |= isinstance(cause, (APIConnectionError, *CONNECTION_FAILURES))
                cause = cause.__cause__
            return connection_error or isinstance(status_code, int) and (status_code == 429 or 500 <= status_code < 600)
        return isinstance(exc, (APIConnectionError, Timeout)) or (
            isinstance(status_code, int) and (status_code in {408, 409, 429} or status_code >= 500)
        )

    retries = min(1, max(0, policy.max_attempts - 1)) if policy is not None else kwargs["num_retries"]
    # LiteLLM otherwise applies this budget in both its wrapper and the OpenAI SDK.
    kwargs["num_retries"] = kwargs["max_retries"] = 0
    call_uuid = str(uuid4())
    headers = {**(kwargs.pop("headers", None) or {}), **(kwargs.pop("extra_headers", None) or {})}
    headers["x-litellm-timeout"] = str(kwargs["timeout"])
    headers["x-litellm-num-retries"] = "0"
    headers["x-litellm-trace-id"] = call_context.trace_id
    stop = stop_after_attempt(1 + retries)
    winner_event = accounting.winner_event if accounting is not None else None
    if winner_event is not None:
        stop = stop | stop_when_event_set(winner_event)
    if policy is not None and policy.remaining_seconds is not None:
        # Leave at least the provider's five-second minimum after the jitter.
        stop = stop | (lambda state: policy.remaining_seconds() - state.upcoming_sleep < 5.0)
    last_error = None
    default_wait = wait_random(min=1.0, max=2.0) if policy is not None else wait_exponential(multiplier=0.5, max=8)

    def retry_wait(state):
        if policy is not None:
            delay = _retry_after_seconds(_gateway_response_headers(state.outcome.exception()).get("retry-after"))
            if delay is not None and delay <= 2.0:
                return wait_random(min=delay, max=2.0)(state)
        return default_wait(state)

    def before_attempt(state):
        nonlocal attempt_started, stream_state
        ownership_lost = current_job_ownership_lost.get()
        if ownership_lost is not None and ownership_lost.is_set():
            raise JobOwnershipLost("job_ownership_lost")
        deadline = current_job_deadline.get()
        if deadline is not None and time.monotonic() >= deadline:
            raise JobRuntimeExceeded("job_runtime_exceeded")
        # A winner can arrive before attempt one or while Tenacity sleeps.
        if winner_event is not None and winner_event.is_set():
            raise last_error if last_error is not None else ProviderHedgeWinnerChosen("provider_hedge_winner_chosen")
        if policy is not None:
            if state.attempt_number > 1 and policy.remaining_seconds is not None:
                remaining = policy.remaining_seconds()
                if remaining < 5.0:
                    raise last_error
                timeout = min(normal_timeout, remaining)
                state.kwargs["timeout"] = timeout
                headers["x-litellm-timeout"] = str(timeout)
        clock = time.monotonic
        attempt_started = clock()
        stream_state = StreamState(started_at=attempt_started, clock=clock)
        call_context.stream_state = stream_state if state.kwargs.get("stream") else None
        call_context.attempts = state.attempt_number
        call_context.call_id = f"{call_uuid}.{state.attempt_number}"
        # The OpenAI route copies headers into SDK extra_headers, replacing that argument.
        state.kwargs["headers"] = {**headers, "x-litellm-call-id": call_context.call_id}

    def before_sleep(state):
        nonlocal last_error
        last_error = state.outcome.exception()
        LiteLLMProvider._emit_call_log(
            event="llm_call_retry", model=call_context.model, context=call_context.context,
            attempt=state.attempt_number, error=type(last_error).__name__,
            **_provider_failure_log_fields(last_error),
            elapsed_ms=round(attempt_seconds() * 1000), sleep_s=state.next_action.sleep,
            hedge_role=accounting.hedge_role if accounting is not None else None,
            call_id=call_context.call_id, trace_id=call_context.trace_id,
        )

    def complete_attempt(**attempt_kwargs):
        try:
            if attempt_kwargs.get("stream"):
                return stream_completion(acompletion, attempt_kwargs, call=call_context, state=stream_state)
            return completion(**attempt_kwargs)
        finally:
            progress = current_llm_progress.get()
            if progress is not None:
                progress()

    return Retrying(
        stop=stop,
        retry=retry_if_exception(retryable),
        wait=retry_wait,
        sleep=winner_event.wait if winner_event is not None else time.sleep,
        before=before_attempt,
        before_sleep=before_sleep,
        reraise=True,
    )(complete_attempt, **kwargs)


def _extract_text(response: Any, *, preserve_whitespace: bool = False) -> str:
    def resolved_text(value: str) -> str:
        return value if preserve_whitespace else value.strip()

    if isinstance(response, dict):
        choices = response.get("choices")
        if isinstance(choices, list) and choices:
            first = choices[0] if isinstance(choices[0], dict) else {}
            message = first.get("message") if isinstance(first, dict) else None
            if isinstance(message, dict):
                content = message.get("content")
                if isinstance(content, str) and content.strip():
                    return resolved_text(content)
                if isinstance(content, list):
                    text_parts: list[str] = []
                    for item in content:
                        if not isinstance(item, dict):
                            continue
                        text = item.get("text")
                        if isinstance(text, str) and text.strip():
                            text_parts.append(text.strip())
                    if text_parts:
                        return "\n".join(text_parts)

        output_text = response.get("output_text")
        if isinstance(output_text, str) and output_text.strip():
            return resolved_text(output_text)
    else:
        choices = getattr(response, "choices", None)
        if isinstance(choices, list) and choices:
            first = choices[0]
            message = getattr(first, "message", None)
            if message is not None:
                content = getattr(message, "content", None)
                if isinstance(content, str) and content.strip():
                    return resolved_text(content)
        output_text = getattr(response, "output_text", None)
        if isinstance(output_text, str) and output_text.strip():
            return resolved_text(output_text)

    raise RuntimeError("provider_litellm_empty_response")


def _response_message(response: Any) -> Any:
    choices = response.get("choices") if isinstance(response, dict) else getattr(response, "choices", None)
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("provider_litellm_workspace_response_invalid")
    first = choices[0]
    return first.get("message") if isinstance(first, dict) else getattr(first, "message", None)


def _extract_workspace_turn_wire(
    response: Any,
    *,
    allowed_tool_names: frozenset[str],
    preserve_text_whitespace: bool = False,
) -> str:
    message = _response_message(response)
    if message is None:
        raise RuntimeError("provider_litellm_workspace_response_invalid")
    tool_calls = field(message, "tool_calls")
    if tool_calls:
        if not isinstance(tool_calls, list):
            raise RuntimeError("provider_litellm_workspace_tool_count_invalid")
        if len(tool_calls) > 1:
            _llm_logger.warning(json.dumps({
                "event": "workspace_turn_extra_tool_calls_dropped",
                "dropped_count": len(tool_calls) - 1,
                "tool_names": [field(field(call, "function"), "name") for call in tool_calls[1:]],
            }))
        tool_call = tool_calls[0]
        tool_call_id = str(field(tool_call, "id") or "").strip()
        function = field(tool_call, "function")
        tool_name = str(field(function, "name") or "").strip()
        raw_arguments = field(function, "arguments")
        if not tool_call_id or tool_name not in allowed_tool_names:
            raise RuntimeError("provider_litellm_workspace_tool_invalid")
        if isinstance(raw_arguments, str):
            try:
                arguments = json.loads(raw_arguments)
            except json.JSONDecodeError as exc:
                raise RuntimeError("provider_litellm_workspace_arguments_invalid") from exc
        else:
            arguments = raw_arguments
        if not isinstance(arguments, dict):
            raise RuntimeError("provider_litellm_workspace_arguments_invalid")
        raw_text = field(message, "content")
        text = raw_text.strip() if isinstance(raw_text, str) else None
        return json.dumps(
            {
                "kind": "tool_call",
                "tool_name": tool_name,
                "arguments": arguments,
                "tool_call_id": tool_call_id,
                "text": text or None,
            },
            sort_keys=True,
        )
    content = _extract_text(
        response,
        preserve_whitespace=preserve_text_whitespace or response_finish_reason(response) == "length",
    )
    return json.dumps(
        {
            "kind": "assistant_message",
            "content": content if preserve_text_whitespace else content.lstrip(),
        },
        sort_keys=True,
    )


def _nonnegative_cost(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        cost = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not cost.is_finite() or cost < 0:
        return None
    return cost


def _reported_cost_from_headers(headers: Any) -> Decimal | None:
    for key, value in _mapping(headers).items():
        normalized = key.strip().lower()
        if normalized in {
            "x-litellm-response-cost",
            "llm_provider-x-litellm-response-cost",
        }:
            cost = _nonnegative_cost(value)
            if cost is not None and cost != 0:
                return cost
    return None


def _provider_reported_cost(response: Any) -> Decimal | None:
    hidden = _mapping(field(response, "_hidden_params"))
    direct = _nonnegative_cost(hidden.get("response_cost"))
    if direct is not None and direct != 0:
        return direct
    for headers in (
        hidden.get("additional_headers"),
        hidden.get("headers"),
        field(response, "_response_headers"),
    ):
        reported = _reported_cost_from_headers(headers)
        if reported is not None:
            return reported
    return None


def _gateway_response_headers(response: Any) -> dict[str, Any]:
    hidden = _mapping(field(response, "_hidden_params"))
    headers: dict[str, Any] = {}
    for source in (
        _mapping(hidden.get("additional_headers")),
        _mapping(field(response, "_response_headers")),
        field(response, "litellm_response_headers") or {},
        field(field(response, "response"), "headers") or {},
    ):
        for key, value in source.items():
            if isinstance(key, str):
                headers.setdefault(key.strip().lower().removeprefix("llm_provider-"), value)
    return headers


def gateway_text(value: Any, limit: int) -> str | None:
    value = value.strip() if isinstance(value, str) else None
    return value if value and len(value) <= limit and "\x00" not in value else None


def gateway_integer(value: Any, *, duration: bool = False) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    # Invalid telemetry must not reject a completed call or overflow its PG Integer column.
    if not number.is_finite() or not 0 <= number <= 2_147_483_647:
        return None
    if not duration and number != number.to_integral_value():
        return None
    return round(number)


def _retry_after_seconds(value: Any) -> float | None:
    if not isinstance(value, str) or len(value) > 128:
        return None
    if re.fullmatch(r"\d+", value, flags=re.ASCII):
        return float(value)
    try:
        date = parsedate_to_datetime(value)
        # The email parser accepts trailing prose; only retain a complete HTTP date.
        if format_datetime(date, usegmt=True) != value:
            return None
        return max(0.0, date.timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return None


def _provider_failure_log_fields(exc: Exception, response: Any = None) -> dict[str, Any]:
    from app.services.job_errors import job_error_code, job_error_detail

    headers = {**_gateway_response_headers(response), **_gateway_response_headers(exc)}
    status = getattr(exc, "status_code", None)
    status = status if type(status) is int and 100 <= status <= 599 else None
    code: str | None = job_error_code(exc)
    code = code if code != type(exc).__name__ else None
    body = _mapping(getattr(exc, "body", None))
    error_body = _mapping(body.get("error", body))
    provider_code = error_body.get("code")
    # Only fixed provider codes may leave the transport; bodies and messages can echo inputs.
    if isinstance(provider_code, str) and provider_code.lower() in {
        "rate_limit_exceeded", "insufficient_quota", "quota_exceeded", "resource_exhausted",
        "too_many_requests", "overloaded_error", "service_unavailable", "internal_error",
        "invalid_request_error", "authentication_error", "permission_denied",
    }:
        code = provider_code.lower()
    detail = job_error_detail(exc)
    if code is not None:
        detail += f"; provider_error_code={code}"
    fields = {
        "error_code": status if status is not None else code,
        "status_code": status,
        "provider_error_code": code,
        "error_detail": detail[:512],
        "gateway_attempted_retries": gateway_integer(headers.get("x-litellm-attempted-retries")),
        "gateway_attempted_fallbacks": gateway_integer(headers.get("x-litellm-attempted-fallbacks")),
    }
    for name, header, limit in (
        ("gateway_call_id", "x-litellm-call-id", 64),
        ("gateway_version", "x-litellm-version", 64),
        ("gateway_model_api_base", "x-litellm-model-api-base", 128),
    ):
        fields[name] = gateway_text(headers.get(header), limit)
    limit_type = headers.get("rate_limit_type")
    if isinstance(limit_type, str) and limit_type in {"requests", "tokens", "max_parallel_requests"}:
        fields["gateway_rate_limit_type"] = limit_type
    error_type = error_body.get("type")
    if isinstance(error_type, str) and error_type in {
        "throttling_error", "rate_limit_error", "authentication_error", "permission_error",
        "invalid_request_error", "internal_server_error",
        "budget_exceeded", "expired_key", "auth_error", "key_model_access_denied",
        "team_model_access_denied", "bad_request_error", "not_found_error", "api_error", "overloaded_error",
    }:
        fields["provider_error_type"] = error_type
    retry_after = headers.get("retry-after")
    if retry_after is not None:
        fields["retry_after"] = retry_after if _retry_after_seconds(retry_after) is not None else "invalid"
    return fields


def _is_litellm_cache_hit(response: Any) -> bool:
    hidden = _mapping(field(response, "_hidden_params"))
    return hidden.get("cache_hit") is True


def _has_litellm_completion_price(model_id: str) -> bool:
    import litellm

    if model_id in MODEL_LIST_PRICES:
        litellm.model_cost[model_id] = dict(MODEL_LIST_PRICES[model_id])
    model_price = litellm.model_cost.get(model_id)
    if not isinstance(model_price, dict):
        return False
    return any(
        value is not None
        and (
            "cost_per_token" in key
            or "cost_per_character" in key
            or "cost_per_second" in key
            or "cost_per_request" in key
        )
        for key, value in model_price.items()
    )


def _extract_llm_cost(
    response: Any,
    *,
    request_params: dict[str, Any],
) -> LLMCostEstimate:
    """Price one response from ordered, explicitly labeled sources."""

    response_model = _response_model_id(response)
    provider_cost = _provider_reported_cost(response)
    if provider_cost is not None:
        return LLMCostEstimate(
            cost_usd=provider_cost,
            cost_source="provider_reported",
            priced_model_id=response_model,
            pricing_catalog_version=None,
        )

    if response_model is None:
        return LLMCostEstimate(
            cost_usd=None,
            cost_source="unpriced",
            priced_model_id=None,
            pricing_catalog_version=LITELLM_PRICING_CATALOG_VERSION,
        )

    if field(response, "usage") is None or _is_litellm_cache_hit(response):
        # Response-cache hits have no provider charge. completion_cost ignores
        # that flag, so leave them unpriced. Provider prefix-cache tokens below
        # remain priced at their discounted rate.
        return LLMCostEstimate(
            cost_usd=None,
            cost_source="unpriced",
            priced_model_id=response_model,
            pricing_catalog_version=LITELLM_PRICING_CATALOG_VERSION,
        )

    priced_model = next(
        (canonical for canonical in MODEL_LIST_PRICES if response_model in MODEL_ID_ALIASES.get(canonical, ())),
        response_model,
    )
    if not _has_litellm_completion_price(priced_model):
        priced_model = next(
            (canonical for canonical, aliases in MODEL_ID_ALIASES.items() if response_model in aliases),
            response_model,
        )
    if not _has_litellm_completion_price(priced_model):
        return LLMCostEstimate(
            cost_usd=None,
            cost_source="unpriced",
            priced_model_id=response_model,
            pricing_catalog_version=LITELLM_PRICING_CATALOG_VERSION,
        )

    try:
        from litellm.cost_calculator import completion_cost

        # The gateway's OpenAI transport metadata overrides model pricing on
        # LiteLLM response objects. Price a canonical copy with full usage;
        # preserve the original served name and metadata in the call record.
        pricing_response = {**_mapping(response), "model": priced_model}
        calculated = completion_cost(
            completion_response=pricing_response,
            model=priced_model,
            call_type="completion",
            optional_params=request_params,
        )
    except Exception:
        calculated = None
    cost = _nonnegative_cost(calculated)
    return LLMCostEstimate(
        cost_usd=cost,
        cost_source="litellm_calculated" if cost is not None else "unpriced",
        priced_model_id=priced_model,
        pricing_catalog_version=(LITELLM_PRICING_CATALOG_VERSION + "+aiw-l280"
                                 if priced_model in MODEL_LIST_PRICES else LITELLM_PRICING_CATALOG_VERSION),
    )


class LiteLLMProvider(CoDesignProvider, AssistantProvider, EvaluatorProvider):
    def __init__(
        self,
        *,
        agent_type: AgentType,
        model_override: str | None = None,
        reasoning_effort: str | None = None,
        thinking_budget_tokens: int | None = None,
        max_retries: int | None = None,
        request_timeout_seconds: float | None = None,
        completion_fn: Callable[..., Any] | None = None,
        available_models: set[str] | None = None,
        resolved_models_by_supported: dict[str, str] | None = None,
    ) -> None:
        settings = get_settings()
        self._base_url = (settings.litellm_base_url or "").strip()
        self._api_key = (settings.litellm_api_key or "").strip()
        self._request_timeout_seconds = max(
            5.0,
            float(
                settings.provider_request_timeout_seconds
                if request_timeout_seconds is None
                else request_timeout_seconds
            ),
        )
        if not self._base_url:
            raise RuntimeError("provider_litellm_base_url_missing")
        if not self._api_key:
            raise RuntimeError("provider_litellm_api_key_missing")

        catalog_models = set(available_models or set())
        resolved_map = dict(resolved_models_by_supported or {})
        if not catalog_models:
            snapshot = get_model_catalog_snapshot()
            catalog_models = set(snapshot.available_models)
            resolved_map = dict(snapshot.resolved_models_by_supported)

        default_model = default_model_for_agent(agent_type)
        candidate_model = (model_override or "").strip() or default_model
        if candidate_model not in SUPPORTED_MODEL_IDS:
            raise RuntimeError("provider_model_not_allowed")
        capabilities = MODEL_CAPABILITIES[candidate_model]

        resolved_model = resolved_map.get(candidate_model)
        if resolved_model is None and candidate_model in catalog_models:
            resolved_model = candidate_model
        if resolved_model is None:
            raise RuntimeError("provider_model_unavailable")
        if resolved_model not in catalog_models:
            raise RuntimeError("provider_model_unavailable")

        # Assistant (AI Assistant, the in-app candidate assistant) defaults lower for latency;
        # the evaluator stays medium: a 52-session golden-set comparison on 2026-09-10 showed
        # high effort at 152/194 vs 153/194 for medium at three times the wall time.
        default_effort = "medium" if agent_type in ("assistant", "evaluator") else "high"
        resolved_effort = (reasoning_effort or default_effort).strip().lower()
        if resolved_effort not in _ALLOWED_REASONING:
            raise RuntimeError("provider_reasoning_effort_invalid")
        if resolved_effort == "xhigh" and not capabilities.xhigh_allowed:
            raise RuntimeError("provider_reasoning_effort_not_supported")

        if thinking_budget_tokens is not None and thinking_budget_tokens <= 0:
            raise RuntimeError("provider_thinking_budget_invalid")
        if thinking_budget_tokens is not None and not capabilities.supports_thinking_budget:
            raise RuntimeError("provider_thinking_budget_not_supported")
        if max_retries is not None and max_retries < 0:
            raise RuntimeError("provider_max_retries_invalid")

        self.agent_type = agent_type
        self.model = candidate_model
        self._capabilities = capabilities
        self._resolved_model = resolved_model
        self.reasoning_effort: ReasoningEffort = resolved_effort  # type: ignore[assignment]
        self.thinking_budget_tokens = thinking_budget_tokens
        self.max_retries = max_retries
        # Provider-owned retry of the identical request on transient transport
        # errors. max_retries==0 means the caller owns retry policy (one HTTP
        # request per claimed attempt), so LiteLLM retries stay off too.
        self._num_retries = settings.provider_num_retries if max_retries is None else max_retries
        self._completion = completion_fn or _default_completion_fn

    def _invoke(
        self,
        prompt: str,
        *,
        context: LLMAccountingContext | None = None,
        messages: list[dict[str, Any]] | None = None,
        tools: list[dict[str, Any]] | None = None,
        response_parser: Callable[[Any], str] | None = None,
        response_format: dict[str, Any] | None = None,
        max_output_tokens: int | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
        recorded_messages: list[dict[str, Any]] | None = None,
        retain_raw_response_body: bool = True,
        request_timeout_seconds: float | None = None,
        max_retries: int | None = None,
        num_retries: int | None = None,
        retry_policy: QuickRetryPolicy | None = None,
        stream: bool = False,
        progress: ProgressSink | None = None,
    ) -> ProviderOutput:
        if reasoning_effort is not None:
            if reasoning_effort not in _ALLOWED_REASONING:
                raise RuntimeError('provider_reasoning_effort_invalid')
            if not self._capabilities.supports_reasoning_effort or (reasoning_effort == 'xhigh' and not self._capabilities.xhigh_allowed):
                raise RuntimeError('provider_reasoning_effort_not_supported')
        started = time.perf_counter_ns()
        if context is None:
            from app.db.llm_call_records import record_missing_llm_call_context

            record_missing_llm_call_context(
                agent_type=self.agent_type,
                provider="litellm",
                model_id_called=self.model,
                model_id_served=self._resolved_model,
            )
            self._emit_call_log(
                event="llm_call_rejected_missing_context",
                model=self.model,
                context=None,
                level=logging.WARNING,
            )
            raise RuntimeError("provider_llm_accounting_context_missing")

        request_kwargs: dict[str, Any] = {
            "model": self._resolved_model,
            "messages": messages or [{"role": "user", "content": prompt}],
            "base_url": self._base_url,
            "api_key": self._api_key,
            "timeout": self._request_timeout_seconds if request_timeout_seconds is None else request_timeout_seconds,
            # LiteLLM proxy is OpenAI-compatible; force OpenAI transport for proxy aliases.
            "custom_llm_provider": "openai",
        }
        effective_max_retries = self.max_retries if max_retries is None else max_retries
        if effective_max_retries is not None:
            request_kwargs["max_retries"] = effective_max_retries
        # The completion adapter owns this budget and disables both SDK retry layers.
        # Stays in _TRANSPORT_KEYS, so fingerprints are unaffected.
        request_kwargs["num_retries"] = (
            min(1, max(0, retry_policy.max_attempts - 1)) if retry_policy is not None
            else self._num_retries if num_retries is None else num_retries
        )
        if stream:
            request_kwargs["stream"] = True
        if tools is not None:
            request_kwargs["tools"] = tools
            request_kwargs["parallel_tool_calls"] = False
        if max_output_tokens is not None:
            request_kwargs["max_tokens"] = max_output_tokens
        if temperature is not None and self._capabilities.supports_temperature:
            request_kwargs["temperature"] = temperature
        if self.agent_type == "evaluator":
            if response_format is None:
                raise RuntimeError("provider_evaluator_response_format_required")
            request_kwargs["messages"] = messages or [
                {
                    "role": "system",
                    "content": "You are AI-Ready Workforce's assessment evaluator.",
                },
                {"role": "user", "content": prompt},
            ]
            request_kwargs["response_format"] = response_format
        elif response_format is not None:
            request_kwargs["response_format"] = response_format
        if self._capabilities.supports_thinking_budget and self.agent_type != "evaluator":
            if self.thinking_budget_tokens is None:
                request_kwargs["extra_body"] = {"thinking": {"type": "adaptive"}}
            else:
                request_kwargs["extra_body"] = {
                    "thinking": {
                        "type": "enabled",
                        "budget_tokens": self.thinking_budget_tokens,
                    }
                }
        elif self._capabilities.supports_reasoning_effort:
            # Always via extra_body: client-side litellm rejects a top-level
            # reasoning_effort for openai-shape custom providers on models it
            # does not classify as reasoning models (gemini-3.7-flash 503'd in
            # the deployed env, 2026-08-23); extra_body merges into the same
            # wire payload the proxy expects.
            request_kwargs["extra_body"] = {"reasoning_effort": reasoning_effort if reasoning_effort is not None else self.reasoning_effort}

        request_fingerprint = compute_request_fingerprint(request_kwargs)
        request_params = normalize_request_params(request_kwargs)

        attempt = current_llm_call_attempt.get()
        completion_context = _CompletionContext(
            context=context, model=self.model, trace_id=attempt.trace_id if attempt is not None else str(uuid4()),
            retry_policy=retry_policy, progress=progress)
        self._emit_call_log(
            event="llm_call_started",
            model=self.model,
            context=context,
            hedge_role=attempt.hedge_role if attempt is not None else None,
            trace_id=completion_context.trace_id,
            request_timeout_seconds=request_kwargs["timeout"],
            num_retries=request_kwargs["num_retries"],
        )

        response = None
        try:
            token = _current_completion_context.set(completion_context)
            try:
                with operation("provider.call"):
                    response = self._completion(**request_kwargs)
            finally:
                _current_completion_context.reset(token)
            cost = _extract_llm_cost(response, request_params=request_params)
            finish_reason = response_finish_reason(response)
        except Exception as exc:
            self._emit_call_log(
                event=("llm_call_skipped_ownership_lost" if isinstance(exc, JobOwnershipLost)
                       else "llm_call_skipped_runtime_exceeded" if isinstance(exc, JobRuntimeExceeded)
                       else "llm_call_failed"),
                model=self.model,
                context=context,
                elapsed_ms=max(0, int((time.perf_counter_ns() - started) / 1_000_000)),
                request_timeout_seconds=request_kwargs["timeout"],
                num_retries=request_kwargs["num_retries"],
                attempts=completion_context.attempts,
                call_id=completion_context.call_id,
                trace_id=completion_context.trace_id,
                hedge_role=attempt.hedge_role if attempt is not None else None,
                error=type(exc).__name__,
                **_provider_failure_log_fields(exc, response),
            )
            raise

        headers = _gateway_response_headers(response)
        gateway_metadata: dict[str, Any] = {}
        for name, value, limit in (
            ("gateway_call_id", headers.get("x-litellm-call-id"), 64),
            ("upstream_response_id", field(response, "id"), 128),
            ("upstream_model", headers.get("x-litellm-model-name"), 128),
        ):
            gateway_metadata[name] = gateway_text(value, limit)
        gateway_metadata.update(
            gateway_duration_ms=gateway_integer(headers.get("x-litellm-response-duration-ms"), duration=True),
            gateway_overhead_ms=gateway_integer(headers.get("x-litellm-overhead-duration-ms"), duration=True),
            gateway_attempted_retries=gateway_integer(headers.get("x-litellm-attempted-retries")),
            gateway_attempted_fallbacks=gateway_integer(headers.get("x-litellm-attempted-fallbacks")),
        )
        latency_ms = max(1, int((time.perf_counter_ns() - started) / 1_000_000))
        metrics = call_metrics(response, completion_context.stream_state)
        if isinstance(context, LLMCallContext):
            from app.db.llm_call_records import (
                record_llm_call,
                request_params_with_prompt_messages,
            )

            def record(hedge_role: str | None = None, winner: bool | None = None) -> None:
                try:
                    record_llm_call(
                        agent_type=self.agent_type,
                        provider="litellm",
                        model_id_called=self.model,
                        model_id_served=self._resolved_model,
                        context=context,
                        request_fingerprint=request_fingerprint,
                        request_params=request_params_with_prompt_messages(
                            request_params,
                            (
                                request_kwargs.get("messages", [])
                                if recorded_messages is None
                                else recorded_messages
                            ),
                        ),
                        raw_response_body=(
                            _raw_response_body_text(response)
                            if retain_raw_response_body
                            else ""
                        ),
                        finish_reason=finish_reason,
                        latency_ms=latency_ms,
                        prompt_tokens=usage_field(response, "prompt_tokens"),
                        completion_tokens=usage_field(response, "completion_tokens"),
                        total_tokens=usage_field(response, "total_tokens"),
                        cost_usd=cost.cost_usd,
                        cost_source=cost.cost_source,
                        priced_model_id=cost.priced_model_id,
                        pricing_catalog_version=cost.pricing_catalog_version,
                        **gateway_metadata,
                        **metrics,
                        hedge_role=hedge_role,
                        winner=winner,
                        thought_heading=progress.heading() if progress is not None else None,
                    )
                except Exception as exc:
                    self._emit_call_log(
                        event="llm_call_record_failed",
                        model=self.model,
                        context=context,
                        latency_ms=latency_ms,
                        error=type(exc).__name__,
                        level=logging.WARNING,
                    )
                    raise

            if attempt is None:
                record()
            else:
                attempt.record = record
        # A completed response is billable even when its content cannot be parsed.
        try:
            content = (response_parser or _extract_text)(response)
        except Exception as exc:
            self._emit_call_log(
                event="llm_call_failed", model=self.model, context=context,
                elapsed_ms=max(0, int((time.perf_counter_ns() - started) / 1_000_000)),
                request_timeout_seconds=request_kwargs["timeout"], num_retries=request_kwargs["num_retries"],
                attempts=completion_context.attempts, call_id=completion_context.call_id,
                trace_id=completion_context.trace_id, hedge_role=attempt.hedge_role if attempt is not None else None,
                error=type(exc).__name__, finish_reason=finish_reason,
                prompt_tokens=usage_field(response, "prompt_tokens"),
                completion_tokens=usage_field(response, "completion_tokens"),
                reasoning_tokens=usage_field(response, "reasoning_tokens", details="completion_tokens_details"),
                **_provider_failure_log_fields(exc, response),
            )
            raise
        completed_log = partial(
            self._emit_call_log,
            event="llm_call_completed",
            model=self.model,
            context=context,
            latency_ms=latency_ms,
            prompt_tokens=usage_field(response, "prompt_tokens"),
            completion_tokens=usage_field(response, "completion_tokens"),
            **call_log_metrics(response, metrics),
            request_timeout_seconds=request_kwargs["timeout"],
            num_retries=request_kwargs["num_retries"],
            attempts=completion_context.attempts,
            call_id=completion_context.call_id,
            trace_id=completion_context.trace_id,
            gateway_call_id=gateway_metadata["gateway_call_id"],
            gateway_version=gateway_text(headers.get("x-litellm-version"), 64),
            gateway_attempted_retries=gateway_metadata["gateway_attempted_retries"],
            gateway_model_api_base=gateway_text(headers.get("x-litellm-model-api-base"), 128),
            gateway_duration_ms=gateway_metadata["gateway_duration_ms"],
            gateway_attempted_fallbacks=gateway_metadata["gateway_attempted_fallbacks"],
        )
        if attempt is None:
            completed_log()
        else:
            attempt.completed_log = completed_log
        if isinstance(context, LLMCallContext):
            emit_ai_call_completed(
                tenant_id=context.tenant_id,
                person_id=context.session_id or context.case_id,
                agent_type=self.agent_type,
                resolved_model=self._resolved_model,
                latency_ms=latency_ms,
            )
        return ProviderOutput(
            content=content,
            model=self.model,
            provider="litellm",
            latency_ms=latency_ms,
            attempts=completion_context.attempts,
            finish_reason=finish_reason,
            model_served=_response_model_id(response),
            prompt_tokens=usage_field(response, "prompt_tokens"),
            completion_tokens=usage_field(response, "completion_tokens"),
            total_tokens=usage_field(response, "total_tokens"),
            cost_usd=cost.cost_usd,
            cost_source=cost.cost_source,
            priced_model_id=cost.priced_model_id,
            pricing_catalog_version=cost.pricing_catalog_version,
            **gateway_metadata,
        )

    @staticmethod
    def _emit_call_log(
        *,
        event: str,
        model: str,
        context: LLMAccountingContext | None,
        latency_ms: int | None = None, elapsed_ms: int | None = None, prompt_tokens: int | None = None,
        completion_tokens: int | None = None, reasoning_tokens: int | None = None, finish_reason: str | None = None,
        first_chunk_ms: int | None = None, first_output_ms: int | None = None, cached_tokens: int | None = None,
        reported_reasoning_tokens: int | None = None,
        request_timeout_seconds: float | None = None, num_retries: int | None = None, attempts: int | None = None,
        attempt: int | None = None, sleep_s: float | None = None, call_id: str | None = None,
        trace_id: str | None = None, gateway_call_id: str | None = None, gateway_version: str | None = None,
        gateway_attempted_retries: int | None = None, gateway_model_api_base: str | None = None,
        gateway_duration_ms: int | None = None, gateway_attempted_fallbacks: int | None = None,
        hedge_role: str | None = None, winner: bool | None = None, error: str | None = None,
        error_code: int | str | None = None, status_code: int | None = None, provider_error_code: str | None = None,
        provider_error_type: str | None = None, gateway_rate_limit_type: str | None = None,
        error_detail: str | None = None, retry_after: str | None = None, level: int = logging.INFO,
    ) -> None:
        payload: dict[str, Any] = {
            "event": event,
            "provider": "litellm",
            "model": model,
        }
        if context is not None:
            payload.update(context.as_log_dict())
            payload["accounting_scope"] = context.accounting_scope
        if latency_ms is not None:
            payload["latency_ms"] = latency_ms
        for key, value in (
            ("elapsed_ms", elapsed_ms), ("prompt_tokens", prompt_tokens), ("completion_tokens", completion_tokens),
            ("first_chunk_ms", first_chunk_ms), ("first_output_ms", first_output_ms), ("cached_tokens", cached_tokens),
            ("reported_reasoning_tokens", reported_reasoning_tokens),
            ("reasoning_tokens", reasoning_tokens), ("finish_reason", finish_reason),
            ("request_timeout_seconds", request_timeout_seconds), ("num_retries", num_retries), ("attempts", attempts),
            ("attempt", attempt), ("sleep_s", sleep_s), ("call_id", call_id), ("trace_id", trace_id),
            ("hedge_role", hedge_role), ("winner", winner), ("gateway_call_id", gateway_call_id),
            ("gateway_version", gateway_version), ("gateway_attempted_retries", gateway_attempted_retries),
            ("gateway_model_api_base", gateway_model_api_base), ("gateway_duration_ms", gateway_duration_ms),
            ("gateway_attempted_fallbacks", gateway_attempted_fallbacks), ("status_code", status_code),
            ("provider_error_code", provider_error_code), ("provider_error_type", provider_error_type),
            ("gateway_rate_limit_type", gateway_rate_limit_type), ("error_detail", error_detail),
            ("retry_after", retry_after),
        ):
            if value is not None:
                payload[key] = value
        if error is not None:
            payload["error"] = error
        if error_code is not None or event == "llm_call_retry":
            payload["error_code"] = error_code
        _llm_logger.log(level, json.dumps(payload))

    @override
    def generate_variant(
        self,
        prompt: str,
        *,
        context: LLMAccountingContext | None = None,
    ) -> ProviderOutput:
        return self._invoke(prompt, context=context)

    @override
    def generate_rubric(
        self,
        prompt: str,
        *,
        context: LLMAccountingContext | None = None,
    ) -> ProviderOutput:
        return self._invoke(prompt, context=context)

    @override
    def contextual_hint(
        self,
        prompt: str,
        *,
        context: LLMAccountingContext | None = None,
    ) -> ProviderOutput:
        return self._invoke(prompt, context=context)

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        *,
        audio_format: str,
        context: LLMCallContext,
    ) -> ProviderOutput:
        if self.agent_type != "assistant":
            raise RuntimeError("provider_audio_transcription_requires_assistant")
        if not isinstance(context, LLMCallContext):
            raise RuntimeError("provider_audio_transcription_context_invalid")
        encoded_audio = base64.b64encode(audio_bytes).decode("ascii")
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": AUDIO_TRANSCRIPTION_INSTRUCTION},
                    {
                        "type": "input_audio",
                        "input_audio": {
                            "data": encoded_audio,
                            "format": audio_format,
                        },
                    },
                ],
            }
        ]
        recorded_messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": AUDIO_TRANSCRIPTION_INSTRUCTION},
                    {
                        "type": "input_audio",
                        "input_audio": {
                            "data": "[REDACTED_AUDIO]",
                            "format": audio_format,
                        },
                    },
                ],
            }
        ]
        return self._invoke(
            AUDIO_TRANSCRIPTION_INSTRUCTION,
            context=context,
            messages=messages,
            temperature=0,
            recorded_messages=recorded_messages,
            retain_raw_response_body=False,
        )

    @override
    def workspace_turn(
        self,
        prompt: str,
        *,
        tools: tuple[AssistantToolDefinition, ...] = (),
        tool_history: tuple[AssistantToolExchange, ...] = (),
        continuation_from: str | None = None,
        system_message: str | None = None,
        context: LLMAccountingContext | None = None,
        retry_policy: QuickRetryPolicy | None = None,
        progress: ProgressSink | None = None,
    ) -> AssistantTurnProviderOutput:
        if not tools:
            raise RuntimeError("provider_litellm_workspace_tools_required")
        output = self._invoke(
            prompt,
            context=context,
            messages=_workspace_messages(prompt, tool_history, continuation_from, system_message),
            tools=[_workspace_tool_wire(tool) for tool in tools],
            response_parser=lambda response: _extract_workspace_turn_wire(
                response, allowed_tool_names=frozenset(tool.name for tool in tools),
                preserve_text_whitespace=continuation_from is not None,
            ),
            max_output_tokens=output_limit(self.model, get_settings().assistant_max_output_tokens),
            retry_policy=retry_policy,
            stream=True,
            progress=progress,
        )
        payload = json.loads(output.content)
        if payload["kind"] == "assistant_message":
            return AssistantTurnTextProviderOutput(
                kind="assistant_message",
                content=payload["content"],
                model=output.model,
                provider=output.provider,
                latency_ms=output.latency_ms,
                finish_reason=output.finish_reason,
                model_served=output.model_served,
                prompt_tokens=output.prompt_tokens,
                completion_tokens=output.completion_tokens,
                total_tokens=output.total_tokens,
                cost_usd=output.cost_usd,
                cost_source=output.cost_source,
                priced_model_id=output.priced_model_id,
                pricing_catalog_version=output.pricing_catalog_version,
            )
        return AssistantTurnToolCallProviderOutput(
            kind="tool_call",
            tool_name=payload["tool_name"],
            arguments=payload["arguments"],
            tool_call_id=payload["tool_call_id"],
            model=output.model,
            provider=output.provider,
            latency_ms=output.latency_ms,
            text=payload.get("text"),
            finish_reason=output.finish_reason,
            model_served=output.model_served,
            prompt_tokens=output.prompt_tokens,
            completion_tokens=output.completion_tokens,
            total_tokens=output.total_tokens,
            cost_usd=output.cost_usd,
            cost_source=output.cost_source,
            priced_model_id=output.priced_model_id,
            pricing_catalog_version=output.pricing_catalog_version,
        )

    @override
    def annotate_segments(self, prompt: str, *, context: LLMCallContext | None = None,
                          request_timeout_seconds: float | None = None,
                          max_retries: int | None = None, num_retries: int | None = None) -> ProviderOutput:
        from app.providers.contracts import SEGMENT_REASONING_EFFORT

        return self._invoke(prompt, context=context, reasoning_effort=SEGMENT_REASONING_EFFORT,
                           request_timeout_seconds=request_timeout_seconds, max_retries=max_retries, num_retries=num_retries,
                           response_format={
            "type": "json_schema", "json_schema": {
                "name": "research_segments", "strict": True,
                "schema": SegmentAnnotations.model_json_schema(),
            },
        })

    @override
    def evaluate_structured(self, prompt: str, *, response_schema: dict[str, Any], context: LLMCallContext,
                            reasoning_effort: str | None = None, system_message: str | None = None,
                            request_timeout_seconds: float | None = None,
                            max_retries: int | None = None, num_retries: int | None = None,
                            retry_policy: QuickRetryPolicy | None = None) -> ProviderOutput:
        return self._invoke(
            prompt, context=context, reasoning_effort=reasoning_effort,
            request_timeout_seconds=request_timeout_seconds, max_retries=max_retries, num_retries=num_retries,
            retry_policy=retry_policy,
            messages=_workspace_messages(prompt, (), None, system_message) if system_message is not None else None,
            response_format=_strict_json_schema_response_format(context.purpose, response_schema),
        )

    def judge_grounding_claims(
        self,
        prompt: str,
        *,
        context: LLMAccountingContext | None = None,
    ) -> ProviderOutput:
        # Sealed-benchmark grounding judge: claim-level classification with a
        # strict schema so the evaluator structured-output contract holds.
        return self._invoke(
            prompt, context=context, response_format=_GROUNDING_CLAIMS_RESPONSE_FORMAT
        )
