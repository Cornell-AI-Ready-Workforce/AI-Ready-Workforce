"""Opt-in scorer transport experiment; application scoring never imports this module."""

import http.client
import json
import socket
from copy import deepcopy

from aiw_scoring.engine_api import Response, TransportError

from app.providers.llm_call_context import JobOwnershipLost
from app.providers.litellm_provider import gateway_integer
from app.services.steps_transport import JUDGE_DIMENSIONS, StepsTransport, _CallSocket, _left, _transport_error
from scripts.scoring_diagnostics.observation import gateway_timings
from app.services.steps_stream_parser import StreamParser, StreamProtocolError, STREAM_BROKEN


class StreamingStepsTransport(StepsTransport):
    """Use existing route, request budget, accounting and retry ownership, with streamed judges and cards."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._streams = []

    def stream_records(self):
        """Observed metadata, including incomplete streams; reported_usage is not a completed-call charge."""
        with self._lock:
            return tuple(deepcopy(row) for row in self._streams)

    def send(self, body):
        result = super().send(body)
        # _post returns the failure first, so the base class accounts for this send.
        if self._ownership_lost.is_set():
            raise JobOwnershipLost("job_ownership_lost")
        return result

    def _post(self, body, headers, end, start, state):
        timing = state.timing
        payload = json.loads(body)
        schema_name = payload.get("response_format", {}).get("json_schema", {}).get("name")
        dimension = next((dim for dim in JUDGE_DIMENSIONS if schema_name == f"{dim}_steps"), None)
        if dimension is None:
            return super()._post(body, headers, end, start, state)
        wire = body
        telemetry = dict(
            nonce=payload["metadata"]["nonce"], dimension=dimension,
            error=None,
            http_status=None, model_served=None, response_id=None, reported_usage=None,
            **gateway_timings({}),
        )
        sock = response = connection = None
        elapsed = lambda: (self._monotonic() - start) * 1000
        parser = StreamParser(telemetry, elapsed)
        try:
            sock = self._connect(end)
            timing["connect_ms"] = elapsed()
            if self._ownership_lost.is_set():
                raise StreamProtocolError("job_ownership_lost")
            connection = (http.client.HTTPSConnection(self._host, self._port, context=self._tls)
                          if self._https else http.client.HTTPConnection(self._host, self._port))
            connection.sock = _StreamSocket(sock, end, self._monotonic, start, timing, self._ownership_lost)
            connection.request("POST", self._path, wire, headers)
            state.fields["request_sent_ms"] = elapsed()
            response = connection.getresponse()
            telemetry["http_status"] = response.status
            telemetry.update(gateway_timings(response.headers))
            timing["headers_ms"] = elapsed()
            if not 200 <= response.status < 300:
                try:
                    return Response(response.status, response.read(), response.headers), None
                except (OSError, http.client.HTTPException) as exc:
                    error = _transport_error(exc)
                    telemetry["error"] = error.name
                    return Response(response.status, b"", response.headers), error
            state.fields["stream"] = (
                response.status == 200 and response.headers.get_content_type() == "text/event-stream"
            )
            if response.headers.get_content_type() != "text/event-stream":
                raise StreamProtocolError("steps_stream_unsupported")
            while not parser.done:
                _left(end, self._monotonic)
                if self._ownership_lost.is_set():
                    raise StreamProtocolError("job_ownership_lost")
                piece = response.read1(8192)
                if not piece:
                    parser.feed(b"", final=True)
                    if not parser.done:
                        raise StreamProtocolError(STREAM_BROKEN)
                else:
                    parser.feed(piece)
            _left(end, self._monotonic)
            envelope = parser.envelope()
            kept_headers = {name: value for name, value in response.headers.items()
                            if name.lower() != "x-litellm-response-duration-ms"}
            return Response(response.status, json.dumps(envelope).encode(), kept_headers), None
        except StreamProtocolError as exc:
            error = TransportError(str(exc))
            telemetry["error"] = error.name
            if parser.rate_limited:
                return Response(response.status, b'{"error":{"code":"rate_limit_exceeded"}}',
                                response.headers), error
            return error, error
        except (OSError, http.client.HTTPException) as exc:
            error = _transport_error(exc)
            telemetry["error"] = error.name
            return error, error
        finally:
            telemetry.update(model_served=parser.model, response_id=parser.identifier,
                             reported_usage=None if parser.usage is None else _usage(parser.usage))
            telemetry["tail_wait_ms"] = elapsed() - (telemetry["last_event_ms"] or 0)
            # Keep the original all-waits maximum; inter-event gaps exclude initial and tail waits.
            telemetry["max_event_gap_ms"] = max(
                telemetry["max_event_gap_ms"], telemetry["tail_wait_ms"],
            )
            if response is not None:
                response.close()
            if connection is not None:
                connection.close()
            if sock is not None:
                sock.close()
            with self._lock:
                self._streams.append(telemetry)


def _usage(value):
    """Keep numeric provider usage for the diagnostic journal; never estimate missing counts."""
    result = {key: number for key in ("prompt_tokens", "completion_tokens", "total_tokens")
              if (number := gateway_integer(value.get(key))) is not None}
    for group, keys in (("completion_tokens_details", ("reasoning_tokens",)),
                        ("prompt_tokens_details", ("cached_tokens",))):
        source = value.get(group)
        if isinstance(source, dict):
            result[group] = {key: number for key in keys if (number := gateway_integer(source.get(key))) is not None}
    return result


class _StreamSocket(_CallSocket):
    """Poll ownership while waiting, without extending the absolute receive deadline."""

    def __init__(self, sock, end, monotonic, start, timing, lost):
        super().__init__(sock, end, monotonic, start, timing)
        self._lost = lost

    def recv_into(self, buffer):
        while True:
            if self._lost.is_set():
                raise StreamProtocolError("job_ownership_lost")
            remaining = _left(self._end, self._monotonic)
            self._sock.settimeout(min(remaining, 0.25))
            try:
                size = self._sock.recv_into(buffer)
            except socket.timeout:
                _left(self._end, self._monotonic)
                continue
            if size and self._timing["first_byte_ms"] is None:
                self._timing["first_byte_ms"] = (self._monotonic() - self._start) * 1000
            return size
