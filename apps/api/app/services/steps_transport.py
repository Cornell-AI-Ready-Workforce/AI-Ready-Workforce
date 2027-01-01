"""The AI Fluency Scorer judge transport: engine request bodies through the platform LiteLLM gateway.

score_session (aiw_scoring.engine_api) calls StepsTransport.send from up to 4 threads at
once, one per dimension, so send is thread-safe. send posts the engine's body bytes, with
the stream controls of steps_stream added and no other byte changed, to the gateway and key
the platform provider uses, at the exact route for the judge or card writers. The body keeps the reasoning
effort that the engine request sets (L320). One card send makes at most 3 HTTP attempts;
a judge send makes at most 2. Each resend runs only after a stall (steps_stream), at once
and with the same bytes. Only the last attempt has no header or gap limit (L632, L692).
The engine runner owns every other retry (MAX_CALLS 6 per dimension), and the
x-litellm-num-retries header turns gateway retries off. Below, a call is one HTTP attempt.

A call ends at the lab's 600 s or at the job deadline, whichever comes first. The limit
covers connect, send and every receive, so delayed headers or a slow body cannot pass it.
A call that reaches the job deadline, or starts with less than 5 s left, raises
JobRuntimeExceeded; a lost job lease raises JobOwnershipLost before a request. A call that
reaches 600 s first returns a timeout TransportError, as in the lab. A 401 or 403 reply
goes back to the engine, which stops the session; every later send returns the same status
with no body and makes no request. sleep is the engine's backoff wait, cut at the deadline.
Each request leaves one StepsCallRecord and one aiw.llm log line; neither holds prompt or
answer text.
"""

from __future__ import annotations

import io
import json
import logging
import socket
import ssl
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import certifi
from aiw_scoring.engine_api import Response, TransportError

from app.core.config import get_settings
from app.core.runtime_mode import is_production
from app.core.telemetry import current_job_type, operation
from app.providers.litellm_provider import gateway_integer, gateway_text
from app.providers.llm_call_context import (
    JobOwnershipLost,
    JobRuntimeExceeded,
    LLMCallContext,
    current_job_deadline,
    current_job_ownership_lost,
    current_llm_progress,
)
from app.providers.model_catalog import (
    GEMINI_4_HYDROGEN_ROUTE,
    get_model_catalog_snapshot,
)
from app.services import steps_stream
from app.services.steps_call_metrics import StepsCallRecord, call_log_fields
from app.services.steps_dns import resolve
from app.services.steps_smoke_transport import SmokeStepsTransport

STEPS_JUDGE_MODEL = "gemini/gemini-4-hydrogen"
STEPS_JUDGE_ROUTE = GEMINI_4_HYDROGEN_ROUTE
STEPS_CARD_MODEL = "gemini/gemini-4-hydrogen"
STEPS_CARD_ROUTE = GEMINI_4_HYDROGEN_ROUTE
# The lab transport's per-call timeout (aiw_scoring.engine_litellm.TIMEOUT), copied
# because apps/api imports only aiw_scoring.engine_api names.
CALL_TIMEOUT_SECONDS = 600.0
# Copied from aiw_scoring.rubric.DIMENSIONS: apps/api imports only the engine_api
# surface, which does not export it. The transport log contract test checks drift.
JUDGE_DIMENSIONS = ("description", "delegation", "discernment", "diligence")
# The platform provider's minimum time for a provider attempt (litellm_provider retry rule).
MIN_CALL_SECONDS = 5.0
AUTH_FAILED = "provider_litellm_auth_failed"
ROUTE_MISMATCH = "provider_litellm_route_mismatch"
RUNTIME_EXCEEDED = "job_runtime_exceeded"
OWNERSHIP_LOST = "job_ownership_lost"
JOB_CONTEXT_MISSING = "steps_transport_job_context_missing"
SMOKE_PRODUCTION_REFUSED = "provider_smoke_production_refused"

_llm_logger = logging.getLogger("aiw.llm")


class _FailedCall(Exception):
    """Mark a returned failure for telemetry without changing the transport result."""


class StepsTransport:
    """The engine Transport for one scoring job. ``deadline`` is a time.monotonic() value.

    ``connect(end)`` returns a connected socket (TLS for https) and must finish by ``end``.
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        deadline: float,
        ownership_lost: threading.Event,
        context: LLMCallContext,
        progress: Callable[[], None] | None = None,
        connect: Callable[[float], socket.socket] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        url = urlsplit(base_url.strip())
        if url.scheme not in ("http", "https") or not url.hostname:
            raise RuntimeError("provider_litellm_base_url_invalid")
        self._model, self.route = _model_and_route(context)
        self._https = url.scheme == "https"
        self._host = url.hostname
        self._port = url.port or (443 if self._https else 80)
        self._path = url.path.rstrip("/") + "/chat/completions"
        self._tls = ssl.create_default_context(cafile=certifi.where()) if self._https else None
        self._key = api_key
        self._deadline = deadline
        self._ownership_lost = ownership_lost
        self._context = context
        # The engine sends on threads outside the worker's job.execute context.
        self._job_type = current_job_type() or "score"
        self._progress = progress
        self._connect = connect or self._open
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._records: list[StepsCallRecord] = []
        self._auth_status: int | None = None
        self._attempts: dict[str, int] = {}

    def __repr__(self) -> str:
        return "StepsTransport()"

    def records(self) -> tuple[StepsCallRecord, ...]:
        with self._lock:
            return tuple(self._records)

    def sleep(self, seconds: float) -> None:
        """The engine's backoff wait: at most the remaining job time; a lost lease ends it at once."""
        self._ownership_lost.wait(max(0.0, min(seconds, self._deadline - self._monotonic())))

    def send(self, body: bytes) -> Response | TransportError:
        payload = json.loads(body)
        if not isinstance(payload, dict) or payload.get("model") != self.route:
            raise RuntimeError(self._refusal(ROUTE_MISMATCH))
        nonce = payload["metadata"]["nonce"]
        if self._ownership_lost.is_set():
            raise JobOwnershipLost(self._refusal(OWNERSHIP_LOST, nonce=nonce))
        with self._lock:
            auth_status = self._auth_status
        if auth_status is not None:
            self._refusal(AUTH_FAILED, nonce=nonce)
            return Response(auth_status)
        schema_name = payload.get("response_format", {}).get("json_schema", {}).get("name")
        try:
            kind = steps_stream.call_kind(schema_name, JUDGE_DIMENSIONS)
            wire = steps_stream.stream_body(body, payload)
        except steps_stream.StreamProtocolError as exc:
            return TransportError(self._refusal(str(exc), nonce=nonce))
        dimension = schema_name.removesuffix("_steps") if kind == "judge" else None
        attempt = None
        if dimension is not None:
            with self._lock:
                attempt = self._attempts[dimension] = self._attempts.get(dimension, 0) + 1
        for resend in range(steps_stream.stall_resends(kind) + 1):
            reply, stalled = self._send_attempt(wire, nonce, dimension, attempt, kind, resend)
            if not stalled:
                return reply
        raise AssertionError("steps_stall_exhausted")

    def _send_attempt(self, body: bytes, nonce: str, dimension: str | None, attempt: int | None,
                      kind: str, resend: int) -> tuple[Response | TransportError, bool]:
        if self._ownership_lost.is_set():
            raise JobOwnershipLost(self._refusal(OWNERSHIP_LOST, nonce=nonce))
        start = self._monotonic()
        remaining = self._deadline - start
        if remaining < MIN_CALL_SECONDS:
            refusal = self._refusal(RUNTIME_EXCEEDED, nonce=nonce, remaining_seconds=round(max(0.0, remaining), 3))
            raise JobRuntimeExceeded(refusal)
        timeout = min(CALL_TIMEOUT_SECONDS, remaining)
        state = steps_stream.AttemptState(self, kind, resend, start, start + timeout)
        call_id = str(uuid4())
        headers = {
            "Authorization": f"Bearer {self._key}",
            "Cache-Control": "no-cache, no-store",
            "Content-Type": "application/json",
            # The two headers that the lab's urllib transport adds.
            "User-Agent": f"Python-urllib/{sys.version_info.major}.{sys.version_info.minor}",
            "Connection": "close",
            "x-litellm-call-id": call_id,
            "x-litellm-num-retries": "0",
            "x-litellm-timeout": str(timeout),
        }
        started_at = datetime.now(UTC)
        timing = state.timing
        try:
            with operation("provider.call", job_type=self._job_type):
                reply, failure = self._post(body, headers, start + timeout, start, state)
                if failure is not None or isinstance(reply, Response) and not 200 <= reply.status < 300:
                    raise _FailedCall
        except _FailedCall:
            pass
        total_ms = (self._monotonic() - start) * 1000
        ended_at = datetime.now(UTC)
        # Every wait of the call ends at start + timeout, the job deadline when timeout == remaining.
        # The clock check keeps an earlier operating-system timeout a plain timeout.
        job_deadline = (
            failure is not None and failure.timeout and timeout == remaining and self._monotonic() >= start + timeout
        )
        envelope = _envelope(reply.body) if isinstance(reply, Response) else None
        usage = envelope.get("usage") if envelope is not None else None
        usage = usage if isinstance(usage, dict) else {}
        details = usage.get("completion_tokens_details")
        cost_reasoning = gateway_integer(details.get("reasoning_tokens")) if isinstance(details, dict) else None
        reasoning = cost_reasoning if cost_reasoning is not None else gateway_integer(usage.get("reasoning_tokens"))
        stream_timing = state.parser.telemetry if state.parser is not None else {}
        cached = usage.get("prompt_tokens_details")
        record = StepsCallRecord(
            call_id=call_id,
            nonce=nonce,
            route=self.route,
            model_served=(gateway_text(envelope.get("model"), 128) if envelope is not None
                          else state.parser.model if state.parser is not None else None),
            litellm_model_id=gateway_text(state.litellm_model_id, 128),
            started_at=started_at,
            ended_at=ended_at,
            timeout_seconds=timeout,
            status=reply.status if isinstance(reply, Response) else None,
            transport_error=None if failure is None else RUNTIME_EXCEEDED if job_deadline else failure.name,
            prompt_tokens=gateway_integer(usage.get("prompt_tokens")),
            completion_tokens=gateway_integer(usage.get("completion_tokens")),
            reasoning_tokens=reasoning,
            cost_reasoning_tokens=cost_reasoning,
            cached_tokens=gateway_integer(cached.get("cached_tokens")) if isinstance(cached, dict) else None,
            first_chunk_ms=(round(stream_timing["first_event_ms"])
                            if stream_timing.get("first_event_ms") is not None else None),
            first_output_ms=(round(stream_timing["first_content_payload_ms"])
                             if stream_timing.get("first_content_payload_ms") is not None else None),
            dimension=dimension, attempt=attempt, resend=resend, total_ms=total_ms, **timing,
        )
        with self._lock:
            self._records.append(record)
            if record.status in (401, 403) and self._auth_status is None:
                self._auth_status = record.status
        ok = record.status is not None and 200 <= record.status < 300 and record.transport_error is None
        self._log(
            "steps_judge_call", logging.INFO if ok else logging.WARNING, **call_log_fields(record),
            **{key: value for key, value in state.fields.items() if key != "resend"},
        )
        if self._progress is not None:
            self._progress()
        if job_deadline:
            raise JobRuntimeExceeded(RUNTIME_EXCEEDED)
        return reply, state.fields["stall"] is not None

    def _post(
        self, body: bytes, headers: dict[str, str], end: float, start: float, state: steps_stream.AttemptState,
    ) -> tuple[Response | TransportError, TransportError | None]:
        """The reply for the engine, and the failure behind it (None when the reply is complete)."""
        return steps_stream.post(self, body, headers, end, start, state)

    def _open(self, end: float) -> socket.socket:
        # socket.create_connection gives each address the whole timeout; here all addresses share ``end``.
        error: OSError = TimeoutError("timed out")
        for family, kind, proto, _, address in resolve(self._host, self._port, end, self._monotonic):
            sock = socket.socket(family, kind, proto)
            try:
                sock.settimeout(_left(end, self._monotonic))
                sock.connect(address)
                if family in (socket.AF_INET, socket.AF_INET6):  # as http.client.HTTPConnection.connect
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                    # Probe silent model calls before the NAT/NLB 350 s idle limit.
                    for option, value in (
                        (getattr(socket, "TCP_KEEPIDLE", getattr(socket, "TCP_KEEPALIVE", None)), 60),
                        (getattr(socket, "TCP_KEEPINTVL", None), 30),
                        (getattr(socket, "TCP_KEEPCNT", None), 3),
                    ):
                        if option is not None:
                            sock.setsockopt(socket.IPPROTO_TCP, option, value)
                break
            except OSError as exc:
                sock.close()
                error = exc
        else:
            raise error
        if self._tls is None:
            return sock
        try:
            sock.settimeout(_left(end, self._monotonic))
            return self._tls.wrap_socket(sock, server_hostname=self._host)
        except BaseException:
            sock.close()
            raise

    def _refusal(self, code: str, **fields: Any) -> str:
        self._log("steps_judge_call_refused", logging.WARNING, route=self.route, code=code, **fields)
        return code

    def _log(self, event: str, level: int, **fields: Any) -> None:
        payload: dict[str, Any] = {"event": event, "provider": "litellm", "model": self._model}
        payload.update(self._context.as_log_dict())
        payload["accounting_scope"] = self._context.accounting_scope
        payload.update(fields)
        _llm_logger.log(level, json.dumps(payload, default=_iso))


class _CallSocket:
    """The socket of one call as http.client sees it: every send and receive ends by ``end``."""

    def __init__(self, sock: socket.socket, end: float, monotonic: Callable[[], float],
                 start: float, timing: dict[str, float | None]) -> None:
        self._sock, self._end, self._monotonic = sock, end, monotonic
        self._start, self._timing = start, timing

    def sendall(self, data: bytes) -> None:
        self._sock.settimeout(_left(self._end, self._monotonic))
        self._sock.sendall(data)

    def recv_into(self, buffer: Any) -> int:
        self._sock.settimeout(_left(self._end, self._monotonic))
        size = self._sock.recv_into(buffer)
        if size and self._timing["first_byte_ms"] is None:
            self._timing["first_byte_ms"] = (self._monotonic() - self._start) * 1000
        return size

    def makefile(self, _mode: str) -> io.BufferedReader:
        return io.BufferedReader(_CallReader(self))

    def close(self) -> None:
        """StepsTransport._post closes the socket after the reply is read."""


class _CallReader(io.RawIOBase):
    def __init__(self, call: _CallSocket) -> None:
        self._call = call

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        return self._call.recv_into(buffer)


def _model_and_route(context: LLMCallContext) -> tuple[str, str]:
    if context.purpose == "steps_judge":
        return STEPS_JUDGE_MODEL, STEPS_JUDGE_ROUTE
    if context.purpose == "steps_cards":
        return STEPS_CARD_MODEL, STEPS_CARD_ROUTE
    raise RuntimeError("steps_transport_purpose_unsupported")


def open_steps_transport(*, context: LLMCallContext) -> StepsTransport | SmokeStepsTransport:
    """The transport for the current job. Call it on the job thread: engine worker threads
    do not inherit the job's deadline, lease-loss event or progress callback, so it captures them.
    AIW_MODEL_PROVIDER=smoke gives the fixed-reply smoke transport, which reads no gateway setting.
    AIW_RUNTIME_ENV=production refuses smoke, so a production score job never serves smoke levels."""
    deadline, ownership_lost = current_job_deadline.get(), current_job_ownership_lost.get()
    if deadline is None or ownership_lost is None:
        raise RuntimeError(JOB_CONTEXT_MISSING)
    settings = get_settings()
    if settings.model_provider == "smoke":
        # runtime_guard accepts smoke on a synthetic staging stack in production mode; scoring does not.
        if is_production(settings.runtime_env):
            raise RuntimeError(SMOKE_PRODUCTION_REFUSED)
        return SmokeStepsTransport(context.purpose)
    base_url = (settings.litellm_base_url or "").strip()
    api_key = (settings.litellm_api_key or "").strip()
    if not base_url:
        raise RuntimeError("provider_litellm_base_url_missing")
    if not api_key:
        raise RuntimeError("provider_litellm_api_key_missing")
    # The transport needs the exact alias even when the catalog resolves a different one.
    _, route = _model_and_route(context)
    if route not in get_model_catalog_snapshot().available_models:
        raise RuntimeError("provider_model_unavailable")
    return StepsTransport(
        base_url=base_url,
        api_key=api_key,
        deadline=deadline,
        ownership_lost=ownership_lost,
        context=context,
        progress=current_llm_progress.get(),
    )


def _left(end: float, monotonic: Callable[[], float]) -> float:
    left = end - monotonic()
    if left <= 0:
        raise TimeoutError("timed out")
    return left


def _transport_error(exc: BaseException) -> TransportError:
    return TransportError(
        type(exc).__name__,
        timeout=isinstance(exc, TimeoutError),
        certificate=isinstance(exc, ssl.SSLCertVerificationError),
    )


def _envelope(raw: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(raw)
    except ValueError, TypeError:
        return None
    return value if isinstance(value, dict) else None


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(type(value).__name__)
