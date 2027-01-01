"""Durable, content-free receipts for opt-in scoring experiments."""

import dataclasses
import hashlib
import json
import os
import threading
import time
from pathlib import Path

from aiw_scoring.engine_runner import Response

from app.providers.litellm_provider import gateway_integer


def gateway_timings(headers):
    return {
        field: gateway_integer(headers.get(header), duration=True)
        for field, header in (
            ("gateway_duration_ms", "x-litellm-response-duration-ms"),
            ("gateway_overhead_ms", "x-litellm-overhead-duration-ms"),
        )
    }


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      default=lambda item: item.isoformat()).encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def record_verdict(journal, row):
    errors = row.get("errors") or []
    codes = {error.get("error") for error in errors if isinstance(error, dict)}
    known = {"route_fallback", "provider_rate_limit", "tls_verify_failed", "authentication_failed"}
    kind = next((code for code in sorted(known) if code in codes), None)
    if kind is None and row.get("validation") == "failed":
        kind = "validation"
    if kind is None and errors:
        kind = "rejected"
    receipt = dict(dimension=row.get("dimension"), stage=row.get("stage"), validation=row.get("validation"),
                   failed=bool(errors), failure_kind=kind)
    if "nonce" in row:
        journal.append("engine_verdict", nonce=row["nonce"], **receipt)
    else:
        journal.append("engine_stop", **receipt)


class Journal:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self._lock = threading.Lock()
        self.start = time.monotonic()

    def append(self, event, **fields):
        row = dict(event=event, elapsed_seconds=time.monotonic() - self.start, **fields)
        with self._lock:
            wire = encode(row) + b"\n"
            while wire:
                wire = wire[os.write(self._fd, wire):]
            os.fsync(self._fd)

    def close(self):
        os.close(self._fd)


class ObservedTransport:
    def __init__(self, inner, journal):
        self.inner, self.journal = inner, journal
        self.route = inner.route

    def records(self):
        return self.inner.records()

    def sleep(self, seconds):
        return self.inner.sleep(seconds)

    def send(self, body):
        request = json.loads(body)
        nonce = request["metadata"]["nonce"]
        normalized = {**request, "metadata": {**request["metadata"], "nonce": "<nonce>"}}
        self.journal.append("send", nonce=nonce,
                            schema=request["response_format"]["json_schema"]["name"],
                            request_sha256=digest(encode(normalized)),
                            messages_sha256=digest(encode(request["messages"])),
                            schema_sha256=digest(encode(request["response_format"])),
                            reasoning_effort=request["reasoning_effort"])
        timings = gateway_timings({})
        try:
            reply = self.inner.send(body)
            cached = None
            if isinstance(reply, Response):
                timings = gateway_timings(reply.headers)
                try:
                    usage = json.loads(reply.body).get("usage") or {}
                    value = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
                    cached = value if type(value) is int and value >= 0 else None
                except (ValueError, TypeError, AttributeError):
                    pass
            self.journal.append("reply", nonce=nonce, cached_tokens=cached)
            return reply
        except BaseException as exc:
            self.journal.append("send_raised", nonce=nonce, error_class=type(exc).__name__)
            raise
        finally:
            streams = [row for row in getattr(self.inner, "stream_records", lambda: ())()
                       if row["nonce"] == nonce]
            # Stream headers are captured before filtering or a later stream failure.
            for stream in streams:
                timings.update({field: stream[field] for field in timings})
            for row in self.inner.records():
                if row.nonce == nonce:
                    self.journal.append("call", **dataclasses.asdict(row), **timings)
            for row in streams:
                self.journal.append("stream", **row)
