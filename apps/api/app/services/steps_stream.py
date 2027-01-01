"""The streamed attempt of the steps transport: the stall limits, the attempt state and one HTTP attempt.

call_kind takes the kind of a send from its response_format json_schema name: a "<dimension>_steps"
name is a judge send. The card writer and the report reviewer share the card limits. Any other
name is refused before a request. stream_body adds the stream controls and changes no other byte.

Card attempts 0 and 1 use CARD_HEADER_LIMIT_SECONDS (30 s) and CARD_RESEND_HEADER_LIMIT_SECONDS
(120 s, L692), respectively, with CARD_GAP_LIMIT_SECONDS (60 s) on both. Judge attempt 0 uses
JUDGE_HEADER_LIMIT_SECONDS (300 s, L632) and JUDGE_GAP_LIMIT_SECONDS (None, no limit).
The header limit counts from the start of the attempt until the response headers are
complete. The gap limit counts from complete headers to the first "data:" line, then from each
"data:" line to the next; a comment line does not reset it.

An attempt that passes a limit fails with stall_headers or stall_gap, and the transport sends
the same bytes again at once: CARD_STALL_RESENDS (2) for cards and JUDGE_STALL_RESENDS (1) for judges.
The last attempt has no header or gap limit: only its own 600 s call end and the job deadline
apply. A limit that does not end before both of these does not apply.

AttemptState holds the limits, the phase and the log fields of one attempt, and it bounds every
socket wait by the current limit. post makes one HTTP attempt. It reads a 200 event stream with
steps_stream_parser.StreamParser and returns the joined chat completion reply; any other reply
goes back as it came. A failed stream returns one named TransportError, with one exception: a
rate-limit error event returns a reply that the engine classifies as a rate limit, or route_fallback
when the headers report a fallback. Nothing falls back
to a plain send, and no failed stream becomes an accepted answer.
A job lease lost during an attempt lets that attempt finish; the transport checks the lease before
each attempt.
"""

from __future__ import annotations

import http.client
import json
import socket
from typing import TYPE_CHECKING, Any

from aiw_scoring.engine_api import Response, TransportError

from app.services.steps_stream_parser import STREAM_BROKEN, StreamParser, StreamProtocolError

if TYPE_CHECKING:
    from app.services.steps_transport import StepsTransport

CARD_SCHEMA = "feedback_assistant_cards"
REVIEW_SCHEMA = "feedback_assistant_review"
CARD_STALL_RESENDS = 2
JUDGE_STALL_RESENDS = 1
CARD_HEADER_LIMIT_SECONDS = 30.0
CARD_RESEND_HEADER_LIMIT_SECONDS = 120.0
CARD_GAP_LIMIT_SECONDS = 60.0
JUDGE_HEADER_LIMIT_SECONDS: float | None = 300.0
JUDGE_GAP_LIMIT_SECONDS: float | None = None
STREAM_BODY_CONFLICT = "StreamBodyConflict"
STREAM_UNKNOWN_KIND = "StreamUnknownKind"
STREAM_TAIL = b', "stream": true, "stream_options": {"include_usage": true}}'
PROGRESS_SECONDS = 30


def stream_body(body: bytes, payload: dict[str, Any]) -> bytes:
    if "stream" in payload or "stream_options" in payload or not body.endswith(b"}"):
        raise StreamProtocolError(STREAM_BODY_CONFLICT)
    return body[:-1] + STREAM_TAIL


def call_kind(schema: Any, dimensions: tuple[str, ...]) -> str:
    if isinstance(schema, str) and schema in {f"{dim}_steps" for dim in dimensions}:
        return "judge"
    if schema in (CARD_SCHEMA, REVIEW_SCHEMA):
        return "card"
    raise StreamProtocolError(STREAM_UNKNOWN_KIND)


def stall_resends(kind: str) -> int:
    return JUDGE_STALL_RESENDS if kind == "judge" else CARD_STALL_RESENDS


class AttemptState:
    def __init__(self, transport: StepsTransport, kind: str, resend: int, start: float, end: float) -> None:
        self.transport, self.start, self.end = transport, start, end
        self.timing: dict[str, float | None] = dict(connect_ms=None, first_byte_ms=None, headers_ms=None)
        header, gap = ((JUDGE_HEADER_LIMIT_SECONDS, JUDGE_GAP_LIMIT_SECONDS) if kind == "judge"
                       else (CARD_HEADER_LIMIT_SECONDS if resend == 0 else CARD_RESEND_HEADER_LIMIT_SECONDS,
                             CARD_GAP_LIMIT_SECONDS))
        last = resend >= stall_resends(kind)
        self.header = None if last else header
        self.gap = None if last else gap
        self.phase = "headers"
        self.phase_start = start
        self.last_progress = start
        self.last_byte: float | None = None
        self.last_data: float | None = None
        self.parser: StreamParser | None = None
        self.litellm_model_id: str | None = None
        self.fields: dict[str, Any] = dict(kind=kind, resend=resend, stream=False,
            request_sent_ms=None, first_body_byte_ms=None, first_content_ms=None, last_byte_ms=None,
            max_data_gap_ms=None, max_gap_before_content_ms=None, max_gap_after_content_ms=None,
            comments_before_content=None, reasoning_deltas_before_content=None, content_deltas=None,
            done=False, finish_reason=None, usage_present=False, stall=None, stall_limit_ms=None)

    def elapsed(self) -> float:
        return (self.transport._monotonic() - self.start) * 1000

    def bound(self) -> float:
        limit = self.header if self.phase == "headers" else self.gap
        limit_end = self.phase_start + limit if limit is not None else self.end
        return min(self.end, limit_end, self.transport._deadline)

    def check(self) -> None:
        now = self.transport._monotonic()
        if now >= self.bound():
            limit = self.header if self.phase == "headers" else self.gap
            if limit is not None and self.phase_start + limit < min(self.end, self.transport._deadline):
                self.fields.update(stall=self.phase, stall_limit_ms=limit * 1000)
                raise StreamProtocolError("stall_" + self.phase)
            raise TimeoutError("timed out")

    def timeout_error(self) -> TransportError:
        try:
            self.check()
        except StreamProtocolError as exc:
            return TransportError(str(exc))
        except TimeoutError:
            pass
        return TransportError("TimeoutError", timeout=True)

    def received(self) -> None:
        now = self.transport._monotonic()
        if self.transport._progress is not None and now - self.last_progress >= PROGRESS_SECONDS:
            self.transport._progress()
            self.last_progress = now

    def body_bytes(self) -> None:
        now = self.transport._monotonic()
        elapsed = self.elapsed()
        if self.fields["first_body_byte_ms"] is None:
            self.fields["first_body_byte_ms"] = elapsed
        phase = "before" if self.fields["first_content_ms"] is None else "after"
        gap = (now - (self.last_byte if self.last_byte is not None else self.phase_start)) * 1000
        key = f"max_gap_{phase}_content_ms"
        self.fields[key] = max(self.fields[key] or 0.0, gap)
        self.last_byte = now
        self.fields["last_byte_ms"] = elapsed

    def sync(self) -> None:
        if self.parser is None:
            return
        if self.last_byte is not None:
            phase = "before" if self.fields["first_content_ms"] is None else "after"
            key = f"max_gap_{phase}_content_ms"
            self.fields[key] = max(self.fields[key] or 0,
                (self.transport._monotonic() - self.last_byte) * 1000)
        t = self.parser.telemetry
        self.fields.update(first_content_ms=t["first_content_payload_ms"],
            comments_before_content=t["comments_before_content"],
            reasoning_deltas_before_content=t["reasoning_deltas_before_content"],
            content_deltas=t["content_deltas"], done=self.parser.done,
            finish_reason=self.parser.finish, usage_present=self.parser.usage is not None)
        last = t["last_data_ms"]
        if last is not None:
            data_at = self.start + last / 1000
            previous = self.last_data if self.last_data is not None else self.phase_start
            self.fields["max_data_gap_ms"] = max(self.fields["max_data_gap_ms"] or 0, (data_at - previous) * 1000)
            self.last_data = self.phase_start = data_at
        previous = self.last_data if self.last_data is not None else self.phase_start
        self.fields["max_data_gap_ms"] = max(self.fields["max_data_gap_ms"] or 0,
                                            (self.transport._monotonic() - previous) * 1000)


class AttemptSocket:
    def __init__(self, sock: socket.socket, state: AttemptState) -> None:
        self.sock, self.state = sock, state

    def settimeout(self, timeout: float) -> None:
        self.state.check()
        self.sock.settimeout(min(timeout, self.state.bound() - self.state.transport._monotonic()))

    def sendall(self, data: bytes) -> None:
        # Sending is bounded by the phase end.
        self.state.check()
        self.sock.settimeout(self.state.bound() - self.state.transport._monotonic())
        self.sock.sendall(data)
        self.state.check()

    def recv_into(self, buffer: Any) -> int:
        self.state.check()
        try:
            size = self.sock.recv_into(buffer)
        except TimeoutError:
            self.state.check()
            raise
        self.state.check()
        if size:
            self.state.received()
        return size


def post(transport: StepsTransport, body: bytes, headers: dict[str, str], end: float, start: float,
         state: AttemptState) -> tuple[Response | TransportError, TransportError | None]:
    # Imported at call time: steps_transport imports steps_stream at module load.
    from app.services.steps_transport import _CallSocket, _transport_error

    timing = state.timing
    sock = response = connection = None
    try:
        sock = transport._connect(state.bound())
        timing["connect_ms"] = state.elapsed()
        state.check()
        connection = (http.client.HTTPSConnection(transport._host, transport._port, context=transport._tls)
                      if transport._https else http.client.HTTPConnection(transport._host, transport._port))
        call_socket = _CallSocket(
            AttemptSocket(sock, state),  # type: ignore[arg-type]
            end, transport._monotonic, start, timing,
        )
        connection.sock = call_socket  # type: ignore[assignment]
        connection.request("POST", transport._path, body, headers)
        state.fields["request_sent_ms"] = state.elapsed()
        response = connection.getresponse()
        timing["headers_ms"] = state.elapsed()
        # A broken stream returns a TransportError with no response headers.
        state.litellm_model_id = response.headers.get("x-litellm-model-id")
        state.header = None
        state.phase, state.phase_start = "gap", transport._monotonic()
        is_stream = response.status == 200 and response.headers.get_content_type() == "text/event-stream"
        state.fields["stream"] = is_stream
        if not is_stream:
            state.gap = None
            try:
                return Response(response.status, response.read(), response.headers), None
            except (OSError, http.client.HTTPException) as exc:
                if 200 <= response.status < 300:
                    raise
                # As in the lab transport (engine_litellm.py:44-52), a non-2xx reply whose body
                # cannot be read keeps its status, with an empty body.
                return Response(response.status, b"", response.headers), _transport_error(exc)
        parser = state.parser = StreamParser({}, state.elapsed)
        while not parser.done:
            state.check()
            piece = response.read1(8192)
            if not piece:
                parser.feed(b"", final=True)
                raise StreamProtocolError(STREAM_BROKEN)
            state.body_bytes()
            parser.feed(piece)
            state.sync()
        return Response(200, json.dumps(parser.envelope()).encode(), response.headers), None
    except StreamProtocolError as exc:
        error = TransportError(str(exc))
        if state.parser is not None and state.parser.rate_limited and response is not None:
            return Response(200, b'{"error":{"code":"rate_limit_exceeded"}}', response.headers), error
        return error, error
    except (OSError, http.client.HTTPException) as exc:
        error = (state.timeout_error() if isinstance(exc, TimeoutError) else
                 _transport_error(exc) if state.parser is None else TransportError(STREAM_BROKEN))
        return error, error
    finally:
        state.sync()
        if response is not None:
            response.close()
        if connection is not None:
            connection.close()
        if sock is not None:
            sock.close()

