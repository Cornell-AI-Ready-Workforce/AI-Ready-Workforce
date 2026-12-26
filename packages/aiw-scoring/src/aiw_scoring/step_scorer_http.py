"""HTTP response metadata, rate limits and retry delays for the scoring engine."""

import math
import time
from email.utils import parsedate_to_datetime
from threading import TIMEOUT_MAX


def response_metadata(row, envelope, headers):
    row["headers"] = {
        name: headers.get(name)
        for name in (
            "x-litellm-call-id",
            "x-litellm-attempted-retries",
            "x-litellm-attempted-fallbacks",
            "x-litellm-model-group",
            "x-litellm-model-id",
        )
        if headers is not None and headers.get(name) is not None
    }
    row["finish_reason"] = None
    if isinstance(envelope, dict):
        row["model"] = envelope.get("model")
        usage = envelope.get("usage") or {}
        if isinstance(usage, dict):
            row["usage"] = {
                k: usage[k] for k in ("prompt_tokens", "completion_tokens") if k in usage
            }
            details = usage.get("completion_tokens_details") or {}
            reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
            if reasoning is not None or "reasoning_tokens" in usage:
                row["usage"]["reasoning_tokens"] = (
                    reasoning if reasoning is not None else usage["reasoning_tokens"]
                )
            details = usage.get("prompt_tokens_details") or {}
            if isinstance(details, dict) and "cached_tokens" in details:
                row["usage"]["prompt_tokens_details"] = {"cached_tokens": details["cached_tokens"]}
        choices = envelope.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            row["finish_reason"] = choices[0].get("finish_reason")
    try:
        return int(row["headers"].get("x-litellm-attempted-fallbacks", 0)) > 0
    except ValueError, TypeError:
        return False


def provider_rate_limit(envelope):
    """Recognize structured provider error codes, without inspecting answer content."""
    error = envelope.get("error") if isinstance(envelope, dict) else None
    if not isinstance(error, dict):
        return False
    return any(
        str(error.get(key, "")).lower()
        in {
            "429",
            "rate_limit_exceeded",
            "rate_limit_error",
            "ratelimiterror",
            "resource_exhausted",
            "too_many_requests",
        }
        for key in ("code", "type", "status", "status_code")
    )


def retry_after_delay(delay, headers):
    try:
        value = headers.get("Retry-After")
        try:
            seconds = float(value)
        except ValueError:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        if math.isfinite(seconds) and 0 <= seconds <= TIMEOUT_MAX:
            delay = max(delay, min(seconds, 60))
    except AttributeError, TypeError, ValueError, OverflowError:
        pass
    return delay
