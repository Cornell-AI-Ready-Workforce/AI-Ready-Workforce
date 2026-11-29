"""Strict SSE completion reconstruction for the streamed send of the steps transport.

No LiteLLM stream builder runs here: only a finish event received on the wire can
complete a response. A gateway's own synthesized finish cannot be distinguished
from the upstream finish without gateway evidence. The scorer diagnostic transport
(scripts.scoring_diagnostics.streaming) uses this parser.
"""

from __future__ import annotations

import codecs
import json
import re
from collections.abc import Callable
from typing import Any

from app.providers.litellm_provider import gateway_text

STREAM_MALFORMED = "StreamMalformed"
STREAM_ERROR_EVENT = "StreamErrorEvent"
STREAM_BROKEN = "StreamBroken"
STREAM_FINISH_ERROR = "StreamFinishError"
STREAM_NO_USAGE = "StreamNoUsage"


class StreamProtocolError(Exception):
    """A fixed error code, never response content."""


class StreamParser:
    def __init__(self, telemetry: dict[str, Any], elapsed: Callable[[], float]) -> None:
        self.telemetry, self.elapsed = telemetry, elapsed
        telemetry.update(
            first_event_ms=None, first_payload_ms=None, last_event_ms=None,
            first_event_wait_ms=None, max_inter_event_gap_ms=0.0, max_event_gap_ms=0.0,
            first_reasoning_payload_ms=None, last_reasoning_payload_ms=None,
            first_content_payload_ms=None, last_content_payload_ms=None,
            finish_ms=None, usage_ms=None, stream_end_ms=None, finish_reason=None,
            event_count=0, heartbeat_count=0, payload_event_count=0,
            usage_missing=True, done_received=False, final_chunk_metadata=[],
            last_data_ms=None, comments_before_content=0, reasoning_deltas_before_content=0,
            content_deltas=0,
        )
        self.decoder = codecs.getincrementaldecoder("utf-8-sig")()
        self.buffer = ""
        self.data: str | None = None
        self.content: list[str] = []
        self.model: str | None = None
        self.identifier: str | None = None
        self.finish: str | None = None
        self.usage: dict[str, Any] | None = None
        self.done = False
        self.rate_limited = False

    def feed(self, raw: bytes, *, final: bool = False) -> None:
        try:
            self.buffer += self.decoder.decode(raw, final=final)
        except UnicodeDecodeError:
            raise StreamProtocolError(STREAM_MALFORMED) from None
        while match := re.search(r"\r\n|\r|\n", self.buffer):
            # CRLF can be fragmented across reads. Do not dispatch that CR twice.
            if match.group() == "\r" and match.end() == len(self.buffer) and not final:
                return
            line, self.buffer = self.buffer[:match.start()], self.buffer[match.end():]
            if not line:
                if self.data is not None:
                    self._event(self.data)
                    self.data = None
            elif line.startswith(":"):
                self._activity(heartbeat=True)
                if not self.content:
                    self.telemetry["comments_before_content"] += 1
            elif line.startswith("data:"):
                if self.done or self.data is not None:
                    raise StreamProtocolError(STREAM_MALFORMED)
                self.telemetry["last_data_ms"] = self._activity()
                self.data = line[5:].removeprefix(" ")
            # EventSource's id/retry/event fields do not carry completion content.
        if final and (self.buffer or self.data is not None):
            raise StreamProtocolError(STREAM_BROKEN)

    def _activity(self, *, heartbeat: bool = False) -> float:
        now = self.elapsed()
        previous = self.telemetry["last_event_ms"]
        # Gap measurements include SSE heartbeats; first_event_ms names the first data event.
        if previous is None:
            self.telemetry["first_event_wait_ms"] = now
        else:
            self.telemetry["max_inter_event_gap_ms"] = max(
                self.telemetry["max_inter_event_gap_ms"], now - previous)
        self.telemetry["max_event_gap_ms"] = max(
            self.telemetry["max_event_gap_ms"], now - (previous if previous is not None else 0))
        self.telemetry["last_event_ms"] = now
        if heartbeat:
            self.telemetry["heartbeat_count"] += 1
        else:
            self.telemetry["event_count"] += 1
            if self.telemetry["first_event_ms"] is None:
                self.telemetry["first_event_ms"] = now
        return now

    def _event(self, data: str) -> None:
        now = self.telemetry["last_data_ms"]
        if data == "[DONE]":
            self.done = True
            self.telemetry.update(done_received=True, stream_end_ms=now)
            return
        try:
            value = json.loads(data)
        except ValueError:
            raise StreamProtocolError(STREAM_MALFORMED) from None
        if not isinstance(value, dict):
            raise StreamProtocolError(STREAM_MALFORMED)
        if "error" in value:
            error = value["error"]
            self.rate_limited = isinstance(error, dict) and any(str(error.get(key, "")).lower() in {
                "429", "rate_limit_exceeded", "rate_limit_error", "ratelimiterror",
                "resource_exhausted", "too_many_requests",
            } for key in ("code", "type", "status", "status_code"))
            raise StreamProtocolError(STREAM_ERROR_EVENT)
        if self.model is None:
            self.model = gateway_text(value.get("model"), 128)
            if self.model is None:
                raise StreamProtocolError(STREAM_MALFORMED)
            self.identifier = gateway_text(value.get("id"), 128)
        usage = value.get("usage")
        if usage is not None:
            if self.usage is not None or not isinstance(usage, dict):
                raise StreamProtocolError(STREAM_MALFORMED)
            self.usage = usage
            self.telemetry.update(usage_missing=False, usage_ms=now)
        choices = value.get("choices")
        if not isinstance(choices, list) or len(choices) > 1:
            raise StreamProtocolError(STREAM_MALFORMED)
        if self.finish is not None or any(isinstance(c, dict) and c.get("finish_reason") is not None for c in choices):
            self.telemetry["final_chunk_metadata"].append(dict(
                event_ms=now, id_present="id" in value, model=self.model,
                system_fingerprint_present="system_fingerprint" in value,
                provider_specific_keys=sorted(value.keys() - {
                    "id", "model", "object", "created", "choices", "usage", "system_fingerprint", "service_tier"})))
        if not choices:
            if usage is None:
                raise StreamProtocolError(STREAM_MALFORMED)
            return
        choice = choices[0]
        if not isinstance(choice, dict) or choice.get("index") != 0 or not isinstance(choice.get("delta"), dict):
            raise StreamProtocolError(STREAM_MALFORMED)
        delta, finish = choice["delta"], choice.get("finish_reason")
        if finish is not None and not isinstance(finish, str):
            raise StreamProtocolError(STREAM_MALFORMED)
        content = delta.get("content")
        if content is not None and not isinstance(content, str):
            raise StreamProtocolError(STREAM_MALFORMED)
        reasoning = any(delta.get(key) for key in (
            "reasoning_content", "reasoning", "thinking_blocks", "reasoning_details",
        ))
        if self.finish is not None and (content or reasoning or finish is not None or any(
            delta.get(key) for key in ("refusal", "tool_calls", "function_call", "audio"))):
            raise StreamProtocolError(STREAM_MALFORMED)
        if delta.get("refusal") or delta.get("tool_calls") or delta.get("function_call") or delta.get("audio"):
            raise StreamProtocolError(STREAM_MALFORMED)
        if content or reasoning:
            self.telemetry["payload_event_count"] += 1
            if self.telemetry["first_payload_ms"] is None:
                self.telemetry["first_payload_ms"] = now
        if reasoning and not self.content:
            self.telemetry["reasoning_deltas_before_content"] += 1
        for kind, present in (("reasoning", reasoning), ("content", bool(content))):
            if present:
                if self.telemetry[f"first_{kind}_payload_ms"] is None:
                    self.telemetry[f"first_{kind}_payload_ms"] = now
                self.telemetry[f"last_{kind}_payload_ms"] = now
        if content:
            self.content.append(content)
            self.telemetry["content_deltas"] += 1
        if finish is not None:
            self.finish = finish
            self.telemetry.update(finish_reason=self.finish, finish_ms=now)

    def envelope(self) -> dict[str, Any]:
        if not self.done:
            raise StreamProtocolError(STREAM_BROKEN)
        if self.finish is None or self.finish == "error":
            raise StreamProtocolError(STREAM_FINISH_ERROR)
        if self.usage is None:
            raise StreamProtocolError(STREAM_NO_USAGE)
        return dict(id=self.identifier, model=self.model,
            choices=[dict(index=0, message=dict(role="assistant", content="".join(self.content)),
                          finish_reason=self.finish)],
            usage=self.usage)


