"""Run one judge dimension behind a transport: the initial, repair and fresh stages, and limits.

The call policy applies the AttemptBudget limits, route-fallback rejection, and fatal
401, 403 and TLS errors; step_scorer_http gives the rate-limit, retry-wait and response
metadata helpers. Scoring uses the bound rubric for repairs and derivation. Call rows keep the
calls.jsonl shape and hold no prompt or answer text. The caller owns session ids, repeats,
queue timing, derivation and the recovery pass: it passes ``RunResult.budget`` back when
``recoverable``.
"""

import email.message
import json
import random
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol
from uuid import uuid4

from aiw_scoring.candidate_table import CandidateTable
from aiw_scoring.candidates import rows_validator
from aiw_scoring.engine_request import REASONING_EFFORTS, request_body
from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.rubric import DIMENSIONS, CompiledRubric
from aiw_scoring.rubric_schemas import wire_schema
from aiw_scoring.step_prompts_v6 import SCORERS
from aiw_scoring.step_schema import compile_prompt
from aiw_scoring.step_scorer_control import RunControl
from aiw_scoring.step_scorer_http import (
    provider_rate_limit,
    response_metadata,
    retry_after_delay,
)
from aiw_scoring.step_scorer_retry import (
    MAX_CALLS,
    READ_TIMEOUT_ATTEMPTS,
    ROUTE_FALLBACK_DELAY,
    ROUTE_FALLBACK_RETRIES,
    AttemptBudget,
)
from aiw_scoring.step_scorer_validation import parse_content

STAGES = ("initial", "repair", "fresh")
FATAL = frozenset({"authentication_failed", "tls_verify_failed"})
RATE_LIMITS = ("http_429", "provider_rate_limit")

Validator = Callable[[str], tuple[dict | None, list[dict]]]


@dataclass(frozen=True)
class Response:
    """An HTTP reply of any status. Header lookup is case-insensitive."""

    status: int
    body: bytes = b""
    headers: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class TransportError:
    """No HTTP reply. ``name`` is the cause's exception class name."""

    name: str
    timeout: bool = False
    certificate: bool = False


class Transport(Protocol):
    """One judge route. score_session calls send from several threads at once (one per
    dimension, up to max_workers), so send must be thread-safe. The result equals the
    sequential run when a reply depends only on its body and the earlier calls of the
    same dimension."""

    def send(self, body: bytes) -> Response | TransportError:
        """POST one request body to the chat completions route."""
        ...


@dataclass(frozen=True)
class DimensionRequest:
    """One judge cell: wire settings and the inputs the legacy validator reads.

    A scoring unit binds its rubric. Standalone version 6 diagnostics use
    only the explicit validation revision (draft_11 for draft 13).
    """

    dimension: str
    model: str
    reasoning_effort: str
    facts: Mapping
    context: Mapping
    scorer: str
    rubric: CompiledRubric | None = field(default=None, kw_only=True)
    candidates: CandidateTable | None = field(default=None, kw_only=True)

    def __post_init__(self):
        if self.dimension not in DIMENSIONS:
            raise ValueError("engine_runner_dimension")
        if self.scorer not in SCORERS:
            raise ValueError("engine_runner_scorer")
        if self.rubric is not None:
            base = self.rubric.base or self.rubric
            if base.specification["revision"] != self.scorer:
                raise ValueError("engine_runner_scorer_mismatch")
        # The shared body builder refuses the same values; refuse before any call.
        if self.reasoning_effort not in REASONING_EFFORTS:
            raise ValueError("reasoning_effort_not_allowed")


@dataclass(frozen=True)
class RunResult:
    """An accepted answer, or a failure code from the last call row.

    Failure codes: invalid_answer, invalid_response, rate_limited,
    route_fallback, read_timeout, transport, http_error,
    attempt_budget_exhausted, or the stop reason of a cancelled control
    (authentication_failed and tls_verify_failed are fatal).
    """

    answer: dict | None
    stage: str | None
    failure: str | None
    stages: tuple[dict, ...]
    budget: AttemptBudget
    recoverable: bool

    @property
    def fatal(self) -> bool:
        return self.failure in FATAL


def validator(request: DimensionRequest, schema: dict, *, wire: dict | None = None) -> Validator:
    """Validate the provider wire first, then the evidence the score will use."""
    prompt = compile_prompt(schema, "")
    dim, facts, context = request.dimension, request.facts, request.context

    def check_fields(data, edits=None):
        if request.rubric is not None:
            if edits is not None:
                data["dis_hand_edits"] = edits
            data, errors = validate_evidence(request.rubric, dim, data, facts, context)
        else:
            from aiw_scoring.step_validation_v6 import validate_v6

            data, errors = validate_v6(
                dim, data, facts, context, prompt=prompt, scorer=request.scorer
            )
            if edits is not None and not errors:
                data["dis_hand_edits"] = edits
        return (None, errors) if errors else (data, [])

    def validate(content):
        data, errors = parse_content(content, prompt)
        return (None, errors) if errors else check_fields(data)

    if request.candidates is not None:
        return rows_validator(request, wire, check_fields)
    return validate


def _headers(values):
    headers = email.message.Message()
    for name, value in values.items():
        headers[name] = value
    return headers


def _envelope(raw):
    try:
        return json.loads(raw)
    except ValueError, TypeError:
        return None


def _failure(row, budget, control):
    if control.cancelled.is_set():
        return control.reason
    if budget.calls >= MAX_CALLS and row.get("stage") != "fresh":
        return "attempt_budget_exhausted"
    field_name, code = row["errors"][0]["field"], row["errors"][0]["error"]
    if field_name == "$run":
        return code
    if field_name == "$response":
        return "invalid_response"
    if field_name != "$http":
        return "invalid_answer"
    if code in RATE_LIMITS:
        return "rate_limited"
    if code == "route_fallback":
        return code
    if code == "transport:TimeoutError" and budget.timeout_ended:
        return "read_timeout"
    if code.startswith(("transport:", "http_5")):
        return "transport"
    return "http_error"


class _Cell:
    def __init__(
        self, request, schema, transport, budget, control, sleep, jitter, validate, record,
        observe_call=None,
    ):
        self.request, self.schema, self.transport = request, wire_schema(schema), transport
        self.budget, self.control, self.sleep, self.jitter = budget, control, sleep, jitter
        self.validate, self.record, self.rows = validate, record, []
        self.observe_call = observe_call

    def keep(self, row):
        # The row is final here: its result is set and later stages make new rows.
        self.rows.append(row)
        if self.record is not None:
            self.record(row)

    def body(self, messages, nonce):
        request = self.request
        return request_body(
            request.dimension,
            messages,
            self.schema,
            model=request.model,
            reasoning_effort=request.reasoning_effort,
            nonce=nonce,
        )

    def call(self, kind, messages):
        """One stage of request_json: retries inside the stage, then one verdict row."""
        budget, control = self.budget, self.control
        retry_reason, delay, read_timeouts, fallback_retries = None, 0, 0, 0
        while True:
            nonce = uuid4().hex
            row = {
                "dimension": self.request.dimension,
                "backend": "litellm",
                "reasoning_effort": self.request.reasoning_effort,
                "nonce": nonce,
                "attempt_kind": "rate_limit_retry"
                if retry_reason in RATE_LIMITS
                else "transport_retry"
                if retry_reason
                else kind,
                "stage": kind,
                "backoff_ms": delay * 1000,
                "http_status": None,
                "usage": {},
                "model": None,
                "validation": "not_run",
                "errors": [],
            }
            if retry_reason:
                row["retry_reason"] = retry_reason
            if control.cancelled.is_set():
                row["errors"] = [{"field": "$run", "error": "cancelled"}]
                return row, None, None
            if not budget.take():
                row["errors"] = [{"field": "$run", "error": "attempt_budget_exhausted"}]
                return row, None, None
            if self.observe_call is not None:
                self.observe_call(self.request.dimension, kind, nonce)
            start = time.monotonic()
            reply = self.transport.send(json.dumps(self.body(messages, nonce)).encode("utf-8"))
            row["call_ms"] = (time.monotonic() - start) * 1000
            failed = isinstance(reply, TransportError)
            status = None if failed else reply.status
            headers = None if failed else _headers(reply.headers)
            timeout = failed and reply.timeout
            read_timeouts += int(timeout)
            row["http_status"] = status
            envelope = None if failed else _envelope(reply.body)
            limited = provider_rate_limit(envelope)
            fallback = response_metadata(row, envelope, headers)
            fatal = (
                "tls_verify_failed"
                if failed and reply.certificate
                else "authentication_failed"
                if status in (401, 403)
                else None
            )
            control.attempt_finished(failed or status >= 500 or fallback, fatal)
            if failed or limited or fallback or not 200 <= status < 300:
                retryable = failed or status == 429 or limited or fallback or 500 <= status < 600
                retry_reason = (
                    "route_fallback"
                    if fallback
                    else "http_429"
                    if status == 429
                    else "provider_rate_limit"
                    if limited
                    else "transport"
                )
                code = (
                    "route_fallback"
                    if fallback
                    else "tls_verify_failed"
                    if failed and reply.certificate
                    else "provider_rate_limit"
                    if limited and status != 429
                    else f"transport:{reply.name}"
                    if failed
                    else f"http_{status}"
                )
                row["errors"] = [{"field": "$http", "error": code}]
                if fatal or (not retryable and kind != "repair"):
                    budget.blocked = True
                if fatal or control.cancelled.is_set():
                    return row, None, None
                rate_limited = not fallback and (status == 429 or limited)
                if fallback:
                    if not budget.available or fallback_retries >= ROUTE_FALLBACK_RETRIES:
                        return row, None, None
                    fallback_retries += 1
                    delay = ROUTE_FALLBACK_DELAY
                elif retryable:
                    retry = (
                        None
                        if timeout and read_timeouts >= READ_TIMEOUT_ATTEMPTS
                        else budget.retry(rate_limited)
                    )
                    if retry is None:
                        budget.timeout_ended |= timeout
                        return row, None, None
                    # The legacy delay formulas, with the jitter source made explicit.
                    delay = (
                        retry_after_delay(min(60, 5 * 2**retry) * self.jitter(0.5, 1.5), headers)
                        if rate_limited
                        else retry_after_delay(
                            self.jitter(0, min(60, 5 * 2**retry)),
                            headers if status == 503 else None,
                        )
                    )
                else:
                    return row, None, None
                if control.cancelled.is_set():
                    return row, None, None
                row["result"] = "retry"
                self.keep(row)
                self.sleep(delay)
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
            accepted, errors = self.validate(content)
            row["validation"] = "failed" if errors else "passed"
            row["errors"] = errors
            return row, content, accepted

    def result(self, answer, stage):
        return RunResult(
            answer=answer,
            stage=stage,
            failure=None
            if answer is not None
            else _failure(self.rows[-1], self.budget, self.control),
            stages=tuple(self.rows),
            budget=self.budget,
            recoverable=answer is None
            and not self.control.cancelled.is_set()
            and self.budget.available
            and not self.budget.timeout_ended,
        )

    def run(self, initial):
        messages, content = initial, None
        for kind in STAGES:
            if not self.budget.available:
                raise RuntimeError("attempt_budget_exhausted")
            if self.control.cancelled.is_set():
                self.keep(
                    {
                        "dimension": self.request.dimension,
                        "backend": "litellm",
                        "attempt_kind": "cancelled",
                        "result": "failed",
                        "validation": "not_run",
                        "usage": {},
                        "call_ms": 0,
                        "errors": [{"field": "$run", "error": self.control.reason}],
                    }
                )
                return self.result(None, None)
            if kind == "repair" and content is None:
                continue
            if kind == "fresh":
                messages = initial
            row, content, accepted = self.call(kind, messages)
            if accepted is not None:
                row["result"] = "accepted"
                self.keep(row)
                return self.result(accepted, kind)
            if self.control.cancelled.is_set():
                row["result"] = "failed"
                row["errors"].append({"field": "$run", "error": self.control.reason})
                self.keep(row)
                return self.result(None, None)
            failed = (
                kind == "fresh"
                or not self.budget.available
                or (
                    row["validation"] == "not_run"
                    and (kind == "initial" or any(e["error"] in RATE_LIMITS for e in row["errors"]))
                )
            )
            row["result"] = "failed" if failed else "invalid"
            self.keep(row)
            if failed:
                return self.result(None, None)
            messages = (
                initial
                + [
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": json.dumps({"errors": row["errors"]})},
                ]
                if kind == "initial" and content is not None
                else initial
            )


def run_dimension(
    request: DimensionRequest,
    messages: list[dict],
    schema: dict,
    transport: Transport,
    *,
    sleep: Callable[[float], object],
    jitter: Callable[[float, float], float] = random.uniform,
    budget: AttemptBudget | None = None,
    control: RunControl | None = None,
    validate: Validator | None = None,
    record: Callable[[dict], object] | None = None,
    observe_call: Callable[[str, str, str], None] | None = None,
    wire: dict | None = None,
) -> RunResult:
    """Score one dimension: initial, repair, then fresh, within one cell budget.

    ``messages`` are the initial chat messages and ``schema`` the dimension's
    wire schema. A batch shares one ``control`` (its stop reason and circuit
    breaker) and passes ``sleep=control.cancelled.wait``. ``validate`` replaces
    the legacy validator only for journal replay. ``record``, when given, receives each
    call row as the cell appends it (the rows of ``RunResult.stages``, in order), so a
    caller can journal a row before the next wait or call.
    """
    cell = _Cell(
        request,
        wire or schema,
        transport,
        AttemptBudget() if budget is None else budget,
        RunControl() if control is None else control,
        sleep,
        jitter,
        validator(request, schema, wire=wire) if validate is None else validate,
        record,
        observe_call,
    )
    return cell.run(list(messages))
