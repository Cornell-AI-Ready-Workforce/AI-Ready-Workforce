"""Strict JSON HTTP transport with bounded, interruptible retries."""

import http.client
import json
import math
import ssl
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from random import uniform
from threading import TIMEOUT_MAX
from uuid import uuid4

from aiw_scoring.step_schema import wire_schema
from aiw_scoring.step_scorer_retry import (
    READ_TIMEOUT_ATTEMPTS,
    ROUTE_FALLBACK_DELAY,
    ROUTE_FALLBACK_RETRIES,
)


def response_metadata(row, envelope, headers):
    row["headers"] = {
        name: headers.get(name)
        for name in (
            "x-litellm-call-id",
            "x-litellm-attempted-retries",
            "x-litellm-attempted-fallbacks",
            "x-litellm-model-group",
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


def rate_limit_delay(retry, headers):
    return retry_after_delay(min(60, 5 * 2**retry) * uniform(0.5, 1.5), headers)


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


def request_json(
    url,
    key,
    *,
    model,
    effort,
    schema_name,
    schema,
    messages,
    triple,
    kind,
    queued_at,
    record,
    validate,
    cancelled=None,
    ssl_context=None,
    attempt_finished=None,
    record_completed=None,
    budget=None,
):
    """Shared strict-JSON transport; record retries without prompt or response text."""
    session, dim, repeat = triple
    retry_reason = None
    rate_retries, transport_retries, delay = 0, 0, 0
    read_timeouts = fallback_retries = 0
    while True:
        nonce = uuid4().hex
        body = {
            "model": model,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema_name,
                    "schema": wire_schema(schema),
                    "strict": True,
                },
            },
            "reasoning_effort": effort,
            "metadata": {"nonce": nonce},
        }
        req = urllib.request.Request(
            url,
            json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {key}",
                "Cache-Control": "no-cache, no-store",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        row = {
            "session": session,
            "dimension": dim,
            "repeat": repeat,
            "backend": "litellm",
            "reasoning_effort": effort,
            "nonce": nonce,
            "attempt_kind": (
                "rate_limit_retry"
                if retry_reason in ("http_429", "provider_rate_limit")
                else "transport_retry"
                if retry_reason
                else kind
            ),
            "stage": kind,
            "backoff_ms": delay * 1000,
            "http_status": None,
            "queue_wait_ms": (time.monotonic() - queued_at) * 1000
            if queued_at is not None and retry_reason is None
            else 0,
            "usage": {},
            "model": None,
            "validation": "not_run",
            "errors": [],
        }
        if retry_reason:
            row["retry_reason"] = retry_reason
        if cancelled is not None and cancelled.is_set():
            row["errors"] = [{"field": "$run", "error": "cancelled"}]
            return row, None, None
        if budget is not None and not budget.take():
            row["errors"] = [{"field": "$run", "error": "attempt_budget_exhausted"}]
            return row, None, None
        start = time.monotonic()
        raw = None
        headers = None
        transport_error = False
        read_timeout = False
        certificate_error = False
        transport_class = "Unknown"
        try:
            context_arg = {"context": ssl_context} if ssl_context is not None else {}
            with urllib.request.urlopen(req, timeout=600, **context_arg) as response:
                row["http_status"] = response.status
                headers = getattr(response, "headers", None)
                raw = response.read()
        except urllib.error.HTTPError as exc:
            row["http_status"] = exc.code
            headers = exc.headers
            try:
                raw = exc.read()
            except OSError, http.client.HTTPException:
                pass
            finally:
                exc.close()
        except (OSError, http.client.HTTPException) as exc:
            transport_error = True
            cause = getattr(exc, "reason", exc)
            transport_class = type(cause if isinstance(cause, BaseException) else exc).__name__
            read_timeout = isinstance(cause, TimeoutError)
            read_timeouts += int(read_timeout)
            certificate_error = isinstance(
                getattr(exc, "reason", exc), ssl.SSLCertVerificationError
            )
        row["call_ms"] = (time.monotonic() - start) * 1000
        status = row["http_status"]
        try:
            envelope = json.loads(raw)
        except ValueError, TypeError:
            envelope = None
        limited = provider_rate_limit(envelope)
        fallback = response_metadata(row, envelope, headers)
        fatal = (
            "tls_verify_failed"
            if certificate_error
            else "authentication_failed"
            if status in (401, 403)
            else None
        )
        if attempt_finished is not None:
            attempt_finished(transport_error or status is None or status >= 500 or fallback, fatal)
        retryable = (
            transport_error
            or status is None
            or status == 429
            or limited
            or fallback
            or 500 <= status < 600
        )
        if transport_error or status is None or limited or fallback or not 200 <= status < 300:
            retry_reason = (
                "route_fallback"
                if fallback
                else "http_429"
                if status == 429
                else "provider_rate_limit"
                if limited
                else "transport"
            )
            row["errors"] = [
                {
                    "field": "$http",
                    "error": "route_fallback"
                    if fallback
                    else "tls_verify_failed"
                    if certificate_error
                    else "provider_rate_limit"
                    if limited and status != 429
                    else (f"transport:{transport_class}" if budget is not None else "transport")
                    if transport_error or status is None
                    else f"http_{status}",
                }
            ]
            if budget is not None and (fatal or (not retryable and kind != "repair")):
                budget.blocked = True
            if fatal or (cancelled is not None and cancelled.is_set()):
                return row, None, None
            rate_limited = not fallback and (status == 429 or limited)
            if budget is None:
                if rate_limited and rate_retries < 4:
                    delay = rate_limit_delay(rate_retries, headers)
                    rate_retries += 1
                elif not rate_limited and retryable and transport_retries < 1:
                    delay = 5
                    transport_retries += 1
                else:
                    return row, None, None
            elif fallback:
                if not budget.available or fallback_retries >= ROUTE_FALLBACK_RETRIES:
                    return row, None, None
                fallback_retries += 1
                delay = ROUTE_FALLBACK_DELAY
            elif retryable:
                retry = (
                    None
                    if read_timeout and read_timeouts >= READ_TIMEOUT_ATTEMPTS
                    else budget.retry(rate_limited)
                )
                if retry is None:
                    budget.timeout_ended |= read_timeout
                    return row, None, None
                delay = (
                    rate_limit_delay(retry, headers)
                    if rate_limited
                    else retry_after_delay(
                        uniform(0, min(60, 5 * 2**retry)), headers if status == 503 else None
                    )
                )
            else:
                return row, None, None
            if cancelled is not None and cancelled.is_set():
                return row, None, None
            row["result"] = "retry"
            record(row)
            if cancelled is None:
                time.sleep(delay)
            else:
                cancelled.wait(delay)
            continue
        content = None
        try:
            usage = envelope.get("usage") or {}
            if not isinstance(usage, dict) or not isinstance(
                usage.get("completion_tokens_details") or {}, dict
            ):
                raise ValueError("invalid usage details")
            content = envelope["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                content = None
                raise ValueError("missing content")
        except ValueError, TypeError, KeyError, IndexError, AttributeError:
            row["validation"] = "failed"
            row["errors"] = [{"field": "$response", "error": "invalid_response"}]
            return row, content, None
        if record_completed is not None:
            record_completed(dict(row, result="completed"))
        accepted, errors = validate(content)
        row["validation"] = "failed" if errors else "passed"
        row["errors"] = errors
        return row, content, accepted
